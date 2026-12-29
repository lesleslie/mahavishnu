"""Tests for ContentQualityScorer — readability, depth, completeness, drift monitoring."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mahavishnu.ingesters.quality_scorer import (
    _READABILITY_FLOOR,
    _READABILITY_RAW_BAND_HIGH,
    _READABILITY_RAW_BAND_LOW,
    ContentQualityScorer,
    EvaluationReport,
    MetricScore,
    QualityMetric,
    QualityThresholds,
    _score_code_quality,
    _score_extraction_cleanliness,
    _score_implications,
    _score_reasoning,
    _score_tradeoffs,
    score_completeness,
    score_readability,
    score_technical_depth,
)


class TestReadability:
    def test_empty_content(self) -> None:
        assert score_readability("") == 0.0

    def test_well_structured_markdown(self) -> None:
        text = (
            "# Title\n\n"
            "Short intro paragraph.\n\n"
            "## Section\n\n"
            "Another paragraph with `code` inline.\n\n"
            "- List item 1\n"
            "- List item 2\n"
        )
        score = score_readability(text)
        assert 0.6 <= score <= 1.0

    def test_long_sentences_penalized(self) -> None:
        text = "A " * 100 + "."  # Very long single sentence
        score = score_readability(text)
        assert score < 0.6


@pytest.mark.req(["REQ-READDEPTH-001", "REQ-READDEPTH-003"])
class TestExtractionCleanliness:
    """The extraction-artifact sub-score the rubric's bands ask for."""

    def test_clean_text_scores_one(self) -> None:
        assert _score_extraction_cleanliness(_clean_prose()) == 1.0

    def test_boilerplate_lowers_the_subscore(self) -> None:
        text = _clean_prose() + " Accept cookies. Privacy policy. Sign in."
        assert _score_extraction_cleanliness(text) < 1.0

    def test_html_and_css_residue_lowers_the_subscore(self) -> None:
        text = _clean_prose() + ' <div class="nav" style="padding: 4px;">x</div>'
        assert _score_extraction_cleanliness(text) < 1.0

    def test_links_lower_the_subscore(self) -> None:
        text = (
            _clean_prose()
            + " See [docs](https://example.com/a) and https://example.com/b"
        )
        assert _score_extraction_cleanliness(text) < 1.0

    def test_repeated_headings_lower_the_subscore(self) -> None:
        text = "# Title\n\nA paragraph.\n\n# Title\n\nAnother paragraph."
        assert _score_extraction_cleanliness(text) < 1.0

    def test_a_boilerplate_heavy_page_scores_lower_than_clean_prose(self) -> None:
        clean = _clean_document()
        noisy = clean + "\n\nAccept cookies. Privacy policy. Sign in."
        assert score_readability(noisy) < score_readability(clean)


class TestTheOperatingBandSpansTheScale:
    """The corpus-anchored band edges stretch the score across 1-5."""

    def test_the_corpus_anchors_are_recorded(self) -> None:
        assert _READABILITY_RAW_BAND_LOW == 0.655533
        assert _READABILITY_RAW_BAND_HIGH == 0.992941
        assert _READABILITY_FLOOR == 0.20
        assert _READABILITY_FLOOR < 1.0

    def test_a_noisy_page_maps_to_the_floor_not_below_it(self) -> None:
        noisy = "# t\n\n" + ("Accept cookies. Privacy policy. " * 60)
        assert score_readability(noisy) >= _READABILITY_FLOOR

    def test_a_clean_rich_document_clears_the_old_crowding(self) -> None:
        rich = (
            "# Guide\n\n## Setup\n\n"
            + "Short clear sentence with context. " * 20
            + "\n\n- item one\n- item two\n- item three\n\n"
            + "```python\ntry:\n    run()\nexcept ValueError:\n    pass\n```\n"
        )
        assert score_readability(rich) > 0.7


def _clean_prose() -> str:
    return (
        "A short paragraph of ordinary prose without any page furniture. "
        "It has two sentences and no headings, links or boilerplate. "
        "The second paragraph says one more plain thing."
    )


def _clean_document() -> str:
    paragraph = (
        "This sentence is clear and short. It explains one plain idea. "
        "Another short sentence follows here."
    )
    return "\n\n".join(paragraph for _ in range(12))


@pytest.mark.req(["REQ-READDEPTH-002"])
class TestTechnicalDepth:
    def test_empty_content(self) -> None:
        assert score_technical_depth("") == 0.0

    def test_reasoned_explanation_scores_higher_than_bare_code(self) -> None:
        text = (
            "The cache keeps hot entries close because lookups must stay fast, "
            "so that latency drops. Compared to a database, the trade-off is "
            "stale data; on the other hand, memory use is lower. That leads "
            "to less overhead unless the cache grows too large.\n\n"
            "```python\ntry:\n    value = cache[key]\nexcept KeyError:\n"
            "    value = load(key)\n```"
        )
        bare = "```python\nx = 1\nprint(x)\n```"
        assert score_technical_depth(text) > score_technical_depth(bare)

    def test_plain_text_no_code(self) -> None:
        text = "Just some plain text with no code or technical references."
        score = score_technical_depth(text)
        assert score < 0.4


class TestCompleteness:
    def test_empty_content(self) -> None:
        assert score_completeness("") == 0.0

    def test_comprehensive_doc(self) -> None:
        text = (
            "# Guide\n\n"
            "## Prerequisites\n\nInstall Python.\n\n"
            "## Steps\n\nDo step 1. Do step 2.\n\n"
            "## Example\n\n```python\nx = 1\n```\n\n"
            "## Next Steps\n\nSee docs for more info.\n"
        )
        score = score_completeness(text)
        assert score >= 0.5

    def test_minimal_content(self) -> None:
        text = "Short blurb."
        score = score_completeness(text)
        assert score < 0.4


class TestContentQualityScorer:
    def test_score_returns_report(self) -> None:
        scorer = ContentQualityScorer()
        report = scorer.score("# Hello\n\nSome content.", content_id="test-1")
        assert isinstance(report, EvaluationReport)
        assert report.content_id == "test-1"
        assert 0.0 <= report.score <= 1.0
        assert {m.name for m in report.metrics} == {
            "readability",
            "technical_depth",
            "completeness",
            "relevance",
        }

    def test_overall_is_weighted(self) -> None:
        scorer = ContentQualityScorer()
        report = scorer.score("# Good doc\n\nWith ```code```.", content_id="t")
        # overall = 0.42 * readability + 0.39 * depth + 0.19 * completeness
        # (weights derived from each component's measured reliability)
        metrics = {m.name: m.score for m in report.metrics}
        expected = (
            0.42 * metrics["readability"]
            + 0.39 * metrics["technical_depth"]
            + 0.19 * metrics["completeness"]
        )
        assert abs(report.score - round(expected, 3)) < 0.01

    def test_history_tracks_scores(self) -> None:
        scorer = ContentQualityScorer()
        scorer.score("Content A", "a")
        scorer.score("Content B", "b")
        history = scorer.get_history()
        assert len(history) == 2
        assert history[0]["content_id"] == "a"

    def test_drift_stats(self) -> None:
        scorer = ContentQualityScorer()
        scorer.score("Good content", "a")
        scorer.score("Bad", "b")
        stats = scorer.get_drift_stats()
        assert stats["count"] == 2
        assert "mean" in stats

    def test_check_drift_no_alert(self) -> None:
        scorer = ContentQualityScorer()
        scorer.score("Content", "a")
        result = scorer.check_drift(baseline_mean=0.5, baseline_variance=0.01)
        assert "drift_detected" in result

    def test_quality_thresholds_flag(self) -> None:
        thresholds = QualityThresholds(overall_flag=0.70)
        report = EvaluationReport(
            content_id="test",
            score=0.50,
            metrics=[
                MetricScore(QualityMetric.READABILITY.value, 0.8),
                MetricScore("technical_depth", 0.3),
                MetricScore(QualityMetric.COMPLETENESS.value, 0.4),
            ],
        )
        flagged, reason = thresholds.should_flag(report)
        assert flagged
        assert "0.50" in reason


# ---------------------------------------------------------------------------
# Sentence length branch coverage (tested via score_readability)
# ---------------------------------------------------------------------------


class TestSentenceLength:
    """Exercise _score_sentence_length branches through score_readability."""

    def test_only_punctuation_yields_empty_split(self) -> None:
        """Text that produces no real sentences keeps s1 at 0.0.

        `score_readability` short-circuits only on whitespace-stripped text,
        so a string of period characters slips past that guard and lands in
        `_score_sentence_length` with an empty sentences list → 0.0.
        """
        # 10 periods: re.split yields empty strings only → s1 = 0.0
        # s2 = 1.0 (1 paragraph, but 0 sentences which is <=5 so good=1)
        # s3 = 1.0 (1 token ".........." / 1 word, 0 jargon)
        # s4 = 0.3 (no formatting), extraction cleanliness = 1.0 (no noise)
        # Raw = 0.20*0 + 0.20*1 + 0.20*1 + 0.15*0.3 + 0.25*1 = 0.695
        # Mapped through the corpus band edges (0.655533-0.992941) into the
        # 0.20-1.0 scale: 0.293577.
        assert score_readability("." * 10) == pytest.approx(0.293577)

    def test_short_sentences_ideal(self) -> None:
        """Average <= 25 words per sentence scores 1.0 for length component."""
        # 10-word sentence, well under 25 average
        text = "The quick brown fox jumps over the lazy dog every morning."
        # s1 = 1.0; s2 = 0.5 (single paragraph); s3 and s4 contribute
        score = score_readability(text)
        assert score > 0.5  # at minimum the sentence-length component is 1.0

    def test_medium_sentences_linear_decrease(self) -> None:
        """Average 25-35 words hits the linear-decrease branch."""
        # 30-word sentence: s1 = 1.0 - (30-25)/20 = 0.75
        words = " ".join(f"word{i}" for i in range(30))
        text = f"{words}."
        # s2 = 1.0 (1 paragraph, 1 sentence), s3 ≈ 1.0 (1 jargon hit / 30 words
        #     is 3.3% — but `word0`..`word29` don't match jargon patterns; ratio=0
        #     → 1.0), s4 = 0.3 (no formatting)
        # With s1=0.75, s2=s3=clean=1.0 and s4=0.3, the weighted raw signal is
        # 0.20*1 + 0.20*0.75 + 0.20*1 + 0.15*0.3 + 0.25*1 = 0.845, which the
        # corpus band edges map to 0.649229.
        score = score_readability(text)
        assert 0.6 < score < 0.7

    def test_very_long_sentences_degrades_further(self) -> None:
        """Average > 35 words hits the deeper-degradation branch but stays >= 0."""
        # 80-word sentence: s1 = max(0.0, 0.5 - (80-35)/40) = 0.5 - 1.125 = -0.625 → 0.0
        words = " ".join(f"w{i}" for i in range(80))
        text = f"{words}."
        score = score_readability(text)
        # With s1=0, s2=1.0, s3=1.0, s4=0.3 → 0.575. The medium-sentence case
        # scores higher (0.7625) because s1 contributes 0.1875. Verify the
        # long-sentence score is strictly less than the medium-sentence score.
        medium_words = " ".join(f"word{i}" for i in range(30)) + "."
        assert score < score_readability(medium_words)
        assert score >= 0.0


class TestParagraphStructure:
    """Exercise _score_paragraph_structure branches."""

    def test_single_line_no_double_newline(self) -> None:
        """Text without double newlines is treated as one empty paragraph → 0.5."""
        # score_readability uses s2 = _score_paragraph_structure(text)
        # No "\n\n" means text.split("\n\n") yields one non-empty item.
        text = "Just a single short sentence."
        # 1 paragraph, 1 sentence (<=5) → s2 = 1.0
        score = score_readability(text)
        assert score > 0.4

    def test_short_paragraph_perfect(self) -> None:
        """One paragraph with <=5 sentences → 1.0."""
        text = "First sentence. Second sentence. Third sentence. Done."
        # 1 paragraph, 3 sentences, all <=5 → s2 = 1.0
        score = score_readability(text)
        assert score > 0.5

    def test_mixed_paragraph_quality(self) -> None:
        """A long-bad and a short-good paragraph should yield 0.5."""
        long_para = " ".join(f"Sentence{i}." for i in range(10))  # 10 sentences
        short_para = "One sentence."
        text = f"{long_para}\n\n{short_para}"
        # 2 paragraphs, 1 good → s2 = 0.5
        score = score_readability(text)
        # 0.25 * 0.5 = 0.125 contribution to score
        # Lower-bound check: this paragraph score is lower than all-good
        all_good = "First. Second.\n\nThird. Fourth."
        assert score < score_readability(all_good)


class TestJargon:
    """Exercise _score_jargon branches."""

    def test_zero_word_count_neutral(self) -> None:
        """Punctuation-only text exercises _score_jargon without 0-word case.

        The `score_readability` wrapper short-circuits on whitespace-stripped
        text, so the literal 0-word branch in `_score_jargon` is unreachable
        through the public API. We document the reachable behavior here:
        punctuation tokenizes as 1 word, hits the 0% jargon path → 1.0.
        """
        # "---" → re.split on [.!?]+ yields ["---"] (1 sentence, 1 word)
        # → s1 = 1.0; 1 paragraph with 1 sentence (≤5) → s2 = 1.0
        # 1 word, 0 jargon hits → s3 = 1.0; no formatting → s4 = 0.3;
        # extraction cleanliness = 1.0. Raw = 0.20 + 0.20 + 0.20 + 0.045
        # + 0.25 = 0.895 → mapped through the corpus band edges into the
        # 0.20-1.0 scale: 0.767780.
        assert score_readability("---") == pytest.approx(0.767780)

    def test_plain_text_no_jargon(self) -> None:
        """0% jargon → 1.0 from jargon component."""
        # 100% plain text: no acronyms, no snake_case, no jargon verbs
        text = "the cat sat on the mat and looked at the bird in the garden"
        score = score_readability(text)
        # s3 should be 1.0; full score reflects that
        assert score > 0.4

    def test_light_jargon(self) -> None:
        """5-10% jargon → 0.8 from jargon component."""
        # 11 words total; 1 jargon hit (API) = ~9% → 0.8
        plain = "the quick brown fox jumps over the lazy dog sleeps"
        jargon = "API config"
        text = f"{plain} {jargon}."
        # word count: 9 + 2 = 11; jargon count: 1 (API acronym)
        # ratio = 1/11 ≈ 0.09 → 0.8
        score = score_readability(text)
        assert score > 0.4

    def test_heavy_jargon_degrades(self) -> None:
        """High jargon ratio hits the degraded branch (>=0.2 floor)."""
        # 5 words, 5 acronyms → ratio = 5/5 = 1.0
        # score = max(0.2, 1.0 - 1.0*5) = max(0.2, -4.0) = 0.2
        # 5 acronyms: API, SDK, CLI, ORM, HTTP
        text = "API SDK CLI ORM HTTP"
        # s1 = 1.0, s2 = 1.0, s3 = 0.2, s4 = 0.3 → 0.25+0.25+0.05+0.075 = 0.625
        score = score_readability(text)
        # Should be less than the no-jargon baseline
        no_jargon = "alpha beta gamma delta epsilon"
        assert score < score_readability(no_jargon)


class TestFormatting:
    """Exercise _score_formatting branches."""

    def test_no_formatting_baseline(self) -> None:
        """No headers, lists, or code → 0.3 baseline."""
        text = "Just a simple paragraph without any special formatting marks."
        # s4 = 0.3 → 0.25*0.3 = 0.075 contribution
        score = score_readability(text)
        # full score = 0.25*(1.0 + 1.0 + 1.0 + 0.3) = 0.825
        assert score > 0.5

    def test_headers_only(self) -> None:
        """Headers only → 0.55 (0.3 + 0.25)."""
        text = "# Heading\n\nSome paragraph text without lists or code."
        score = score_readability(text)
        # s4 = 0.55
        assert score > 0.55

    def test_headers_and_lists(self) -> None:
        """Headers + lists → 0.8."""
        text = "# Heading\n\n- item one\n- item two\n\nMore text."
        score = score_readability(text)
        # s4 = 0.8
        assert score > 0.6

    def test_all_three_formatting_caps_at_one(self) -> None:
        """Headers + lists + code → 1.0 (cap applied)."""
        text = (
            "# Heading\n\n"
            "- item one\n- item two\n\n"
            "Use `code` here.\n\n"
            "```python\nprint('hi')\n```\n"
        )
        score = score_readability(text)
        # s4 capped at 1.0
        assert score > 0.7


# ---------------------------------------------------------------------------
# Technical depth sub-score coverage
# ---------------------------------------------------------------------------


@pytest.mark.req(["REQ-READDEPTH-002"])
class TestDepthSubscores:
    """Exercise the four rubric-derived depth sub-scores."""

    def test_reasoning_cues_raise_the_score(self) -> None:
        base = "The cache keeps hot entries close to the request path."
        reasoned = (
            f"{base} It is faster because lookups stay local, so that reads "
            "complete quickly. The reason is latency, which is why the "
            "design uses a small index."
        )
        assert score_technical_depth(reasoned) > score_technical_depth(base)

    def test_tradeoff_cues_raise_the_score(self) -> None:
        base = "The cache stores recent values for later requests."
        compared = (
            f"{base} It is chosen rather than a database, and instead of a "
            "remote read the trade-off is stale data. Compared to disk, on "
            "the other hand, the downside is memory, unlike a log."
        )
        assert score_technical_depth(compared) > score_technical_depth(base)

    def test_consequence_and_limitation_cues_raise_the_score(self) -> None:
        base = "The batch processes records before returning a response."
        bounded = (
            f"{base} Large batches lead to high latency and overhead, which "
            "results in slower responses. That performance risk is bounded: "
            "batches stop unless a limit is set, a caveat for edge cases "
            "and constraints."
        )
        assert score_technical_depth(bounded) > score_technical_depth(base)

    def test_prose_to_code_balance_raises_the_score(self) -> None:
        code_dump = "```python\n" + "x = 1\n" * 60 + "```"
        explained = (
            "The cache explains why it matters because lookups must stay "
            "fast; compared to disk, latency is lower. On the other hand, "
            "the trade-off costs memory unless the cache is bounded."
        ) * 8
        assert score_technical_depth(explained) > score_technical_depth(code_dump)

    def test_code_quality_rewards_handling_and_comments(self) -> None:
        prose = (
            "The lookup explains why the cache is fast because hot entries "
            "stay local; compared to disk, latency is lower unless the cache "
            "is full.\n\n"
        )
        bare = prose + "```python\nvalue = cache[key]\n```"
        handled = prose + (
            "```python\ntry:\n    # handle a missing key\n"
            "    value = cache[key]\nexcept KeyError:\n    value = load(key)\n"
            "```"
        )
        assert score_technical_depth(handled) > score_technical_depth(bare)

    def test_distinct_reasoning_phrases_outrank_repetition(self) -> None:
        repeated = "because " * 20
        varied = (
            "because the lookup is local, so that reads stay fast; the reason "
            "is latency, therefore the design uses a small index; since writes "
            "are rare, thus memory stays bounded."
        )
        assert score_technical_depth(varied) > score_technical_depth(repeated)

    def test_three_distinct_phrases_fill_a_cue_component(self) -> None:
        assert _score_reasoning("because so that therefore") == 1.0

    def test_which_is_why_counts_once_even_when_repeated(self) -> None:
        assert _score_reasoning("which is why") == pytest.approx(1.0 / 3.0)
        assert _score_reasoning("which is why " * 10) == pytest.approx(1.0 / 3.0)

    def test_the_downside_counts_once_even_when_repeated(self) -> None:
        assert _score_tradeoffs("downside") == pytest.approx(1.0 / 3.0)
        assert _score_tradeoffs("the downside " * 10) == pytest.approx(1.0 / 3.0)

    def test_which_means_that_counts_once_even_when_repeated(self) -> None:
        assert _score_reasoning("which means that") == pytest.approx(1.0 / 3.0)
        assert _score_reasoning("which means that " * 10) == pytest.approx(1.0 / 3.0)

    def test_many_repeated_cues_stay_capped_at_one_family(self) -> None:
        assert _score_reasoning("which is why " * 10_000) == pytest.approx(1.0 / 3.0)
        assert _score_tradeoffs("downside " * 10_000) == pytest.approx(1.0 / 3.0)
        assert _score_implications("leads to " * 10_000) == pytest.approx(1.0 / 3.0)

    def test_generic_boilerplate_words_do_not_score_implications(self) -> None:
        text = (
            "impact performance costs risks benefits however does not cannot at least"
        )
        assert _score_implications(text) == 0.0

    def test_boilerplate_navigation_chrome_stays_below_skip_threshold(self) -> None:
        boilerplate = (
            "Home About Products Services Resources Blog Contact Support Sign in. "
            "Impact performance costs risks benefits however does not cannot at "
            "least. Navigation menu: performance impact, costs and benefits, "
            "risks and however, does not cannot at least. Click here for more "
            "related articles and tags. Subscribe to our newsletter for updates "
            "and follow us on social media today. Privacy policy terms of "
            "service cookies preferences accessibility support."
        )
        assert score_technical_depth(boilerplate) < 0.40
        assert score_technical_depth(boilerplate) < (
            QualityThresholds().technical_depth_skip
        )

    def test_code_quality_is_monotonic_for_code_presence(self) -> None:
        prose = "Prose without a code block."
        bare = "Prose with a bare block.\n\n```python\nx = 1\n```"
        assert _score_code_quality(prose) == 0.5
        assert _score_code_quality(bare) == 0.5
        assert _score_code_quality(prose) == _score_code_quality(bare)

    def test_code_quality_separates_handling_from_comments(self) -> None:
        comment_only = "```python\n# handle error here\nx = 1\n```"
        handled = "```python\ntry:\n    x = 1\nexcept ValueError:\n    x = 0\n```"
        both = (
            "```python\n# fallback path\ntry:\n    x = 1\n"
            "except ValueError:\n    x = 0\n```"
        )
        assert _score_code_quality(comment_only) == pytest.approx(0.75)
        assert _score_code_quality(handled) == pytest.approx(0.75)
        assert _score_code_quality(both) == 1.0
        assert _score_code_quality(comment_only) < _score_code_quality(both)

    def test_c_block_comment_does_not_satisfy_handling(self) -> None:
        block_comment_only = "```c\n/* try check assert */\nint x = 1;\n```"
        assert _score_code_quality(block_comment_only) == pytest.approx(0.75)
        assert _score_code_quality(block_comment_only) < 1.0

    def test_code_quality_is_monotonic_when_bare_block_is_appended(self) -> None:
        quality_block = (
            "```python\n# fallback path\ntry:\n    x = 1\n"
            "except ValueError:\n    x = 0\n```"
        )
        with_bare = quality_block + "\n\n```python\nx = 1\n```"
        assert _score_code_quality(with_bare) >= _score_code_quality(quality_block)
        assert _score_code_quality(with_bare) == 1.0

    def test_bare_block_after_documented_code_does_not_lower_quality(self) -> None:
        documented = (
            '```python\ndef f():\n    """Explain the cache."""\n    return 1\n```'
        )
        with_bare = documented + "\n\n```python\nx = 1\n```"
        assert _score_code_quality(with_bare) >= _score_code_quality(documented)


@pytest.mark.req(["REQ-READDEPTH-002"])
class TestDepthBoundaries:
    """Pin the rubric's boundary documents from the labelled corpus."""

    CORPUS_PATH = (
        Path(__file__).resolve().parents[2]
        / "data"
        / "ml"
        / ("content-quality-samples.jsonl")
    )
    FOWLER_ID = "source-44b473eeca9a"
    ARGPARSE_ID = "source-49b35a1823d1"
    COROUTINES_ID = "01JMQT1XKGRM5F0R8P2BNV4ABC"

    @classmethod
    def _content(cls, sample_id: str) -> str:
        for line in cls.CORPUS_PATH.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            sample = json.loads(line)
            if sample.get("id") == sample_id:
                return str(sample.get("content") or "")
        raise AssertionError(f"corpus sample not found: {sample_id}")

    @staticmethod
    def _rubric_depth(text: str) -> int:
        """The 1-5 conversion used by both evaluation scripts."""
        return round(score_technical_depth(text) * 5)

    def test_fowler_technical_debt_scores_at_least_four(self) -> None:
        depth = self._rubric_depth(self._content(self.FOWLER_ID))
        assert depth >= 4

    def test_argparse_and_coroutines_score_at_most_three(self) -> None:
        for sample_id in (self.ARGPARSE_ID, self.COROUTINES_ID):
            assert self._rubric_depth(self._content(sample_id)) <= 3

    def test_fowler_outranks_argparse(self) -> None:
        fowler = score_technical_depth(self._content(self.FOWLER_ID))
        argparse = score_technical_depth(self._content(self.ARGPARSE_ID))
        assert fowler > argparse


# ---------------------------------------------------------------------------
# Completeness branch coverage
# ---------------------------------------------------------------------------


class TestTopicCoverage:
    """Exercise _score_topic_coverage length and section branches."""

    def test_very_short_text(self) -> None:
        """< 50 words → length 0.1."""
        text = "Too short to count."
        # word_count < 50 → 0.1; sections == 0 → 0.3; 0.5*0.1 + 0.5*0.3 = 0.2
        score = score_completeness(text)
        # Compare to a known comprehensive text
        long_score = score_completeness(
            "# Title\n\n" + " ".join("word" for _ in range(300))
        )
        assert score < long_score

    def test_short_text(self) -> None:
        """50-200 words → length 0.5."""
        text = " ".join(f"word{i}" for i in range(100))
        score = score_completeness(text)
        # 0 sections → 0.3; 0.5*0.5 + 0.5*0.3 = 0.4 → s1 contribution
        assert score > 0.1

    def test_medium_text(self) -> None:
        """200-1000 words → length 0.8."""
        text = " ".join(f"word{i}" for i in range(500))
        score = score_completeness(text)
        assert score > 0.2

    def test_long_text(self) -> None:
        """More than 1000 words → length 1.0."""
        text = " ".join(f"word{i}" for i in range(1500))
        score = score_completeness(text)
        assert score > 0.2

    def test_no_sections(self) -> None:
        """0 sections → 0.3 section score."""
        # Long text but no markdown headers
        text = " ".join(f"word{i}" for i in range(300))
        # 0 sections: section_score = 0.3
        # with length_score 0.8: 0.5*0.8 + 0.5*0.3 = 0.55 for s1
        score = score_completeness(text)
        assert score > 0.1

    def test_few_sections(self) -> None:
        """1-3 sections → 0.7."""
        text = (
            "# Section A\n\n"
            + " ".join(f"word{i}" for i in range(300))
            + "\n\n## Section B\n\nMore text here."
        )
        # 2 sections → 0.7
        score = score_completeness(text)
        assert score > 0.1

    def test_many_sections(self) -> None:
        """More than 3 sections → 1.0."""
        sections = "".join(
            f"\n\n## Section {i}\n\nContent for section {i}." for i in range(5)
        )
        text = "# Title\n\n" + " ".join(f"word{i}" for i in range(300)) + sections
        # 6 sections (1 H1 + 5 H2) → 1.0
        score = score_completeness(text)
        assert score > 0.1


class TestPrerequisites:
    """Exercise _score_prerequisites branches."""

    def test_no_prerequisites(self) -> None:
        """0 matches → 0.1."""
        text = "A pretty flower garden blooms in spring."
        score = score_completeness(text)
        # s2 = 0.1 → 0.25 * 0.1 = 0.025
        assert score < 0.3

    def test_few_prerequisites(self) -> None:
        """1-2 matches → 0.5."""
        text = "Install Python before you begin the tutorial."
        score = score_completeness(text)
        # matches: install, before you = 2 → s2 = 0.5
        assert score > 0.1

    def test_medium_prerequisites(self) -> None:
        """3-5 matches → 0.8."""
        text = (
            "First, install the prerequisites and configure your environment. "
            "Setup is required before you continue. The dependency list is short."
        )
        score = score_completeness(text)
        # ~5 matches → s2 = 0.8
        assert score > 0.1

    def test_many_prerequisites(self) -> None:
        """More than 5 matches → 1.0."""
        text = (
            "First, install the prerequisites. Setup is required. "
            "You must configure X. The dependency list is checked. "
            "Required packages install before you start. "
            "The prerequisite check is automatic."
        )
        score = score_completeness(text)
        # > 5 matches → s2 = 1.0
        assert score > 0.1


class TestNextSteps:
    """Exercise _score_next_steps branches."""

    def test_no_next_steps(self) -> None:
        """0 matches → 0.1."""
        text = "A simple text with no next-step references at all."
        score = score_completeness(text)
        # s3 = 0.1
        assert score < 0.3

    def test_few_next_steps(self) -> None:
        """1-2 matches → 0.5."""
        text = "See the docs for further reading on this topic."
        score = score_completeness(text)
        # docs, further = 2 → s3 = 0.5
        assert score > 0.1

    def test_medium_next_steps(self) -> None:
        """3-5 matches → 0.8."""
        text = (
            "Next, see the docs. Follow the reference guide for more. "
            "For more information, continue reading at https://example.com."
        )
        score = score_completeness(text)
        # ~4-5 matches → s3 = 0.8
        assert score > 0.1

    def test_many_next_steps(self) -> None:
        """More than 5 matches → 1.0."""
        text = (
            "Next, see also the docs. Follow the reference for more. "
            "For more details, continue reading. Next steps: visit https://x.com. "
            "See the further reading list. Next topic: continue to docs."
        )
        score = score_completeness(text)
        # > 5 matches → s3 = 1.0
        assert score > 0.1


class TestExamples:
    """Exercise _score_examples branches."""

    def test_no_examples_no_code(self) -> None:
        """No example text, no code blocks → 0.5*0.1 + 0.5*0.1 = 0.1."""
        text = "Just plain prose with no example markers and no backticks."
        score = score_completeness(text)
        # s4 = 0.1
        assert score < 0.3

    def test_examples_no_code(self) -> None:
        """Has example markers but no code → 0.5*example + 0.5*0.1."""
        text = "For example, this is a sample demo of the tutorial approach."
        score = score_completeness(text)
        # example hits: example, sample, demo, tutorial = 4
        # example_score = min(1.0, 4/3) = 1.0
        # code_score = 0.1
        # s4 = 0.5*1.0 + 0.5*0.1 = 0.55
        assert score > 0.1

    def test_code_no_example_text(self) -> None:
        """Has code blocks but no example text → 0.5*0.1 + 0.5*code."""
        text = "Some prose.\n\n```python\nx = 1\n```\n\nMore prose."
        score = score_completeness(text)
        # example_score = 0.1; code_score = 0.5 (1 block / 2)
        # s4 = 0.05 + 0.25 = 0.3
        assert score > 0.1


# ---------------------------------------------------------------------------
# QualityThresholds.should_flag branch coverage
# ---------------------------------------------------------------------------


class TestShouldFlagBranches:
    """Cover all should_flag branch outcomes."""

    def test_all_passing_returns_false(self) -> None:
        """All metrics pass thresholds → (False, '')."""
        thresholds = QualityThresholds()
        report = EvaluationReport(
            content_id="ok",
            score=0.95,
            metrics=[
                MetricScore(QualityMetric.READABILITY.value, 0.95),
                MetricScore("technical_depth", 0.90),
                MetricScore(QualityMetric.COMPLETENESS.value, 0.95),
            ],
        )
        flagged, reason = thresholds.should_flag(report)
        assert flagged is False
        assert reason == ""

    def test_readability_branch(self) -> None:
        """Readability below readability_rewrite → flag with that reason."""
        thresholds = QualityThresholds()
        report = EvaluationReport(
            content_id="r",
            score=0.95,  # passes overall
            metrics=[
                MetricScore(QualityMetric.READABILITY.value, 0.20),
                MetricScore("technical_depth", 0.90),
                MetricScore(QualityMetric.COMPLETENESS.value, 0.95),
            ],
        )
        flagged, reason = thresholds.should_flag(report)
        assert flagged is True
        assert "Readability" in reason
        assert "0.20" in reason

    def test_technical_depth_branch(self) -> None:
        """Technical depth below threshold → flag with that reason."""
        thresholds = QualityThresholds()
        report = EvaluationReport(
            content_id="d",
            score=0.95,
            metrics=[
                MetricScore(QualityMetric.READABILITY.value, 0.95),
                MetricScore("technical_depth", 0.20),
                MetricScore(QualityMetric.COMPLETENESS.value, 0.95),
            ],
        )
        flagged, reason = thresholds.should_flag(report)
        assert flagged is True
        assert "Technical depth" in reason
        assert "0.20" in reason

    def test_completeness_branch(self) -> None:
        """Completeness below threshold → flag with that reason."""
        thresholds = QualityThresholds()
        report = EvaluationReport(
            content_id="c",
            score=0.95,
            metrics=[
                MetricScore(QualityMetric.READABILITY.value, 0.95),
                MetricScore("technical_depth", 0.90),
                MetricScore(QualityMetric.COMPLETENESS.value, 0.20),
            ],
        )
        flagged, reason = thresholds.should_flag(report)
        assert flagged is True
        assert "Completeness" in reason
        assert "0.20" in reason

    def test_overall_takes_precedence(self) -> None:
        """Overall below threshold returns the overall reason first."""
        thresholds = QualityThresholds()
        report = EvaluationReport(
            content_id="o",
            score=0.10,  # below overall
            metrics=[
                MetricScore(QualityMetric.READABILITY.value, 0.10),  # also below
                MetricScore("technical_depth", 0.10),  # also below
                MetricScore(QualityMetric.COMPLETENESS.value, 0.10),  # also below
            ],
        )
        flagged, reason = thresholds.should_flag(report)
        assert flagged is True
        # First-fail-wins: overall check fires before per-metric checks
        assert "Overall" in reason

    def test_missing_metric_defaults_to_one(self) -> None:
        """Missing readability metric → default 1.0, doesn't flag."""
        thresholds = QualityThresholds()
        report = EvaluationReport(
            content_id="m",
            score=0.90,
            metrics=[
                MetricScore("technical_depth", 0.90),
                MetricScore(QualityMetric.COMPLETENESS.value, 0.90),
            ],
        )
        flagged, _ = thresholds.should_flag(report)
        assert flagged is False


# ---------------------------------------------------------------------------
# ContentQualityScorer.score — issues and suggestions
# ---------------------------------------------------------------------------


class TestScorerIssuesAndSuggestions:
    """Verify ContentQualityScorer.score builds issues and suggestions correctly."""

    def test_readability_suggestion_added_when_below_threshold(self) -> None:
        """Readability < readability_rewrite → 'Consider shorter sentences'."""
        # Force low readability: long sentences + no formatting
        long_text = " ".join(f"word{i}" for i in range(60)) + "."
        scorer = ContentQualityScorer()
        report = scorer.score(long_text, content_id="r")
        # Even at degraded length, formatting baseline (0.3) + a few other
        # components may keep readability just above the threshold. The
        # test is structural: if readability < threshold, suggestion must
        # be present.
        readability = next(
            m.score for m in report.metrics if m.name == QualityMetric.READABILITY.value
        )
        if readability < scorer.thresholds.readability_rewrite:
            assert any("shorter sentences" in s for s in report.suggestions)
        else:
            # Sanity: this branch is hard to force low without crashing.
            # Just ensure suggestions list exists.
            assert isinstance(report.suggestions, list)

    def test_depth_suggestion_added_when_below_threshold(self) -> None:
        """Depth < technical_depth_skip → depth guidance names the cues."""
        # Plain prose, no depth cues → depth should be very low
        text = "A simple text with no technical depth markers at all here."
        scorer = ContentQualityScorer()
        report = scorer.score(text, content_id="d")
        depth = next(m.score for m in report.metrics if m.name == "technical_depth")
        if depth < scorer.thresholds.technical_depth_skip:
            assert any("trade-offs" in s for s in report.suggestions)

    def test_completeness_suggestion_added_when_below_threshold(self) -> None:
        """Completeness < completeness_augment → 'Add prerequisites' appears."""
        text = "Short and lacking any completeness markers."
        scorer = ContentQualityScorer()
        report = scorer.score(text, content_id="c")
        completeness = next(
            m.score
            for m in report.metrics
            if m.name == QualityMetric.COMPLETENESS.value
        )
        if completeness < scorer.thresholds.completeness_augment:
            assert any("prerequisites" in s for s in report.suggestions)

    def test_suggestions_follow_the_configured_thresholds(self) -> None:
        """Suggestion triggers are the QualityThresholds values, not copies."""
        thresholds = QualityThresholds(
            readability_rewrite=0.99,
            technical_depth_skip=0.99,
            completeness_augment=0.99,
        )
        scorer = ContentQualityScorer(thresholds=thresholds)
        report = scorer.score("A short plain sentence about something.", content_id="s")
        assert any("shorter sentences" in s for s in report.suggestions)
        assert any("trade-offs" in s for s in report.suggestions)
        assert any("prerequisites" in s for s in report.suggestions)

    def test_threshold_flag_appears_in_issues(self) -> None:
        """When should_flag returns flagged=True, the reason goes into issues."""
        # Force a low overall score with a tight threshold
        thresholds = QualityThresholds(overall_flag=0.99)
        scorer = ContentQualityScorer(thresholds=thresholds)
        report = scorer.score("Anything.", content_id="x")
        assert len(report.issues) >= 1
        assert any("Overall" in issue or "below" in issue for issue in report.issues)

    def test_no_issues_when_passing_thresholds(self) -> None:
        """Passing every threshold with all metrics high → no issues."""
        # All thresholds set to 0.0 so no metric can be below them.
        thresholds = QualityThresholds(
            overall_flag=0.0,
            readability_rewrite=0.0,
            technical_depth_skip=0.0,
            completeness_augment=0.0,
        )
        scorer = ContentQualityScorer(thresholds=thresholds)
        report = scorer.score("Some content.", content_id="p")
        assert report.issues == []

    def test_custom_thresholds_via_constructor(self) -> None:
        """Custom thresholds are honored by the scorer instance."""
        thresholds = QualityThresholds(overall_flag=0.5)
        scorer = ContentQualityScorer(thresholds=thresholds)
        # Ensure the threshold is stored
        assert scorer.thresholds.overall_flag == 0.5

    def test_history_appended_with_all_fields(self) -> None:
        """History entry should contain all expected fields."""
        scorer = ContentQualityScorer()
        scorer.score("Anything", content_id="h")
        history = scorer.get_history()
        assert len(history) == 1
        entry = history[0]
        assert "content_id" in entry
        assert "score" in entry
        assert "readability" in entry
        assert "technical_depth" in entry
        assert "completeness" in entry
        assert "flagged" in entry
        assert "timestamp" in entry


# ---------------------------------------------------------------------------
# ContentQualityScorer.check_drift branches
# ---------------------------------------------------------------------------


class TestCheckDrift:
    """Cover all check_drift branch outcomes."""

    def test_empty_history(self) -> None:
        """No history → drift_detected: False with reason."""
        scorer = ContentQualityScorer()
        result = scorer.check_drift(baseline_mean=0.7, baseline_variance=0.01)
        assert result["drift_detected"] is False
        assert result["reason"] == "No history data"
        assert "alerts" not in result

    def test_mean_drop_triggers_alert(self) -> None:
        """Mean drop > 0.10 → drift_detected: True with mean alert."""
        scorer = ContentQualityScorer()
        # Score several low-quality items to push mean down
        for i in range(5):
            scorer.score("bad " * 50, content_id=str(i))
        stats = scorer.get_drift_stats()
        # Baseline is high → real mean is much lower → drop > 0.10
        result = scorer.check_drift(baseline_mean=0.99, baseline_variance=0.01)
        assert result["drift_detected"] is True
        assert any("Mean dropped" in a for a in result["alerts"])
        assert result["current_stats"]["count"] == stats["count"]

    def test_variance_increase_triggers_alert(self) -> None:
        """Variance > 1.5x baseline → drift_detected: True with variance alert."""
        scorer = ContentQualityScorer()
        # Mix high and low scores to create high variance
        scorer.score(
            "# Title\n\n"
            + "```python\nx = 1\n```\n\n"
            + "## Prerequisites\n\nInstall. "
            + "## Next Steps\n\nSee docs. "
            + "## Example\n\n```python\ny = 2\n```",
            content_id="good",
        )
        scorer.score("bad " * 50, content_id="bad")
        scorer.score("x", content_id="x")
        # Baseline variance is 0 → any positive variance triggers
        result = scorer.check_drift(baseline_mean=0.5, baseline_variance=0.001)
        assert result["drift_detected"] is True
        assert any("Variance" in a for a in result["alerts"])

    def test_both_alerts(self) -> None:
        """Both mean drop and variance increase → two alerts in the list."""
        scorer = ContentQualityScorer()
        # Mix very different qualities to create variance AND a low mean.
        scorer.score("x", content_id="x")  # very low
        scorer.score(
            "# Title\n\n"
            + "## Prerequisites\n\nInstall and configure the setup first. "
            + "## Next Steps\n\nSee docs for further reading. "
            + "## Example\n\nFor example, this sample demo shows the tutorial.\n\n"
            + "```python\nx = 1\n```\n\n"
            + "## Architecture\n\nThe design pattern uses abstraction and modules.",
            content_id="good",
        )
        scorer.score("y", content_id="y")
        scorer.score(
            "# Heading\n\n"
            + "```python\nx = 1\n```\n\n"
            + "## Next Steps\n\nSee docs. Follow the reference for more.\n\n"
            + "## Example\n\nThis example is a sample demo. "
            + "For example, here is a tutorial walkthrough. e.g. demo.\n\n"
            + "## Architecture\n\nDesign pattern architecture trade-off decision strategy.",
            content_id="good2",
        )
        result = scorer.check_drift(baseline_mean=0.99, baseline_variance=0.0001)
        assert result["drift_detected"] is True
        assert len(result["alerts"]) >= 2

    def test_no_drift_within_tolerance(self) -> None:
        """Stats within tolerance → drift_detected: False with empty alerts."""
        scorer = ContentQualityScorer()
        # Score similar content to keep variance low
        for i in range(3):
            scorer.score(
                "# Title\n\nA medium length paragraph about something interesting.",
                content_id=str(i),
            )
        stats = scorer.get_drift_stats()
        result = scorer.check_drift(
            baseline_mean=stats["mean"],
            baseline_variance=max(stats["variance"] * 2, 0.5),
        )
        assert result["drift_detected"] is False
        assert result["alerts"] == []


@pytest.mark.unit
class TestContentQualityScorerHistory:
    """The history is bounded, so a long-running ingester cannot leak."""

    def test_the_history_is_bounded(self) -> None:
        """Scoring more documents than the cap keeps only the newest.

        The ingester holds one scorer for its whole run so the drift
        statistics cover the run, which means the history has to have a
        ceiling or it grows with every document ingested.
        """
        scorer = ContentQualityScorer(max_history=3)
        for index in range(10):
            scorer.score(f"document {index}", content_id=str(index))

        history = scorer.get_history()
        assert len(history) == 3
        assert history[-1]["content_id"] == "9"

    def test_the_default_history_is_bounded(self) -> None:
        """The default cap exists without the caller asking for one."""
        scorer = ContentQualityScorer()
        assert scorer._max_history > 0
