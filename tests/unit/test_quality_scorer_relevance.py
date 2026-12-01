"""Tests for the RELEVANCE metric of the content quality scorer.

RELEVANCE is declared in ``QualityMetric`` but nothing produced it.
The rubric (``docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md``) defines it as
"alignment with the knowledge base's target domains and utility for
downstream RAG retrieval". Domain alignment needs knowledge of the
knowledge base, which a per-document scorer does not have, so the
scorer computes the retrievability half.
"""

from __future__ import annotations

import pytest

from mahavishnu.ingesters import quality_scorer

REFERENCE = """A cache key is an identifier that addresses one cached entry. The cache key
derives from the function arguments and the declared file dependencies. A pool
selector is a strategy that chooses which pool receives a task. The route
request carries the estimated duration of the task. A worker pool is a set of
workers that execute dispatched tasks. The merge gate is a quality check that
runs before a change lands."""

BOILERPLATE = """Home Products Pricing Blog Docs Careers Support Legal Contact
Sign in Cart Wishlist Account Settings Orders Returns Shipping
Cookie policy Privacy Terms Careers Press Kit Investors"""

RANT = """This framework is absolutely terrible and whoever wrote the router clearly
does not understand anything. The whole thing is a joke. I hate every single
part of it. The docs are useless and the tests are worse. Nobody should ever
use this code, honestly."""

#: Ordinary technical prose. It asserts things about its nouns, but not
#: with the six glossary verbs, so a detector that counts only those
#: finds nothing in it.
REALISTIC = """The cache stores each rendered page under a key derived from the request
URL and the build fingerprint. A lookup consults the in-memory map before it
touches the disk, so a warm entry costs a dictionary read. The eviction
policy compares the last access timestamp against the configured TTL and
drops the oldest entry once the map exceeds its capacity limit. The route
request carries an estimate of the task duration, and the selector uses that
estimate to choose a pool. The worker manager spawns a worker for each queued
task and returns the result to the caller. Nothing here reaches the network
when the map holds the entry the caller asked for."""

#: The same claims, stated less often: one assertion in 149 words.
SPARSE = """The cache stores each rendered page under a key derived from the request URL
and the build fingerprint. Builds run from a clean checkout every time, so the
first request after a deploy pays for the whole dependency tree. Operators
notice when a build takes longer than usual, and the first thing they check is
whether the tree grew. The tree is rebuilt on every run, which is slower than
it needs to be but keeps the result honest. Nothing in the pipeline caches
across builds, so a cold checkout pays the full cost. That trade was made
early, when build times were short enough not to matter, and it has not been
revisited since. The directory layout has stayed the same through several
rewrites of the tooling around it, and the rewrite that touched it last left
the cache alone because nothing in the change reached that far."""

#: The same claims, stated more often: four assertions in 130 words.
DENSE = """The cache stores each rendered page under a key derived from the request URL
and the build fingerprint. The lookup consults the in-memory map before it
touches the disk, so a warm entry costs a dictionary read. The eviction
policy compares the last access timestamp against the configured TTL and drops
the oldest entry once the map exceeds its capacity limit. The route request
carries an estimate of the task duration, and the selector uses that estimate
to choose a pool. The worker manager spawns a worker for each queued task
and returns the result to the caller. The merge gate runs the checks before
a change lands, and the pool manager records the decision before publishing
it. The ingester stores the content and tracks the result of the write."""


@pytest.mark.unit
class TestScoreRelevance:
    """The metric exists, is bounded, and separates the cases it should."""

    def test_returns_a_bounded_score(self) -> None:
        """The score is a fraction, like every other metric in the module."""
        score = quality_scorer.score_relevance(REFERENCE)
        assert isinstance(score, float)
        assert 0.0 <= score <= 1.0

    def test_empty_content_scores_zero(self) -> None:
        """Nothing to retrieve from nothing."""
        assert quality_scorer.score_relevance("") == 0.0
        assert quality_scorer.score_relevance("   \n\t ") == 0.0

    def test_reference_content_beats_boilerplate(self) -> None:
        """A page of navigation chrome is not reference material.

        This is the case the extraction quality gate exists for: a
        crawler that ingests a nav page instead of the article.
        """
        assert quality_scorer.score_relevance(REFERENCE) > (
            quality_scorer.score_relevance(BOILERPLATE)
        )

    def test_reference_content_beats_an_opinionated_rant(self) -> None:
        """A rant is not reference material either."""
        assert quality_scorer.score_relevance(REFERENCE) > (
            quality_scorer.score_relevance(RANT)
        )

    def test_boilerplate_scores_at_or_near_zero(self) -> None:
        """Chrome and marketing copy define nothing, so they score low."""
        assert quality_scorer.score_relevance(BOILERPLATE) < 0.2

    def test_ordinary_prose_scores_materially_above_zero(self) -> None:
        """A document that asserts things about its nouns is not scored zero.

        The metric used to count only the six glossary verbs, so ordinary
        technical prose — which asserts things with other verbs — came
        out at 0.00 and the report read "poorly relevant" for the
        official documentation.
        """
        score = quality_scorer.score_relevance(REALISTIC)
        assert score >= 0.5, f"ordinary prose scored {score}"

    def test_the_score_is_graded_rather_than_binary(self) -> None:
        """Two documents with different densities get different scores.

        A signal that takes one value across a corpus cannot say
        anything about any document in it.
        """
        sparse = quality_scorer.score_relevance(SPARSE)
        dense = quality_scorer.score_relevance(DENSE)
        assert 0.0 < sparse < dense <= 1.0, (
            f"expected 0 < {sparse} < {dense} <= 1"
        )

    def test_more_assertions_never_score_lower(self) -> None:
        """The measure is monotone in the number of assertions."""
        assert quality_scorer.score_relevance(DENSE) > (
            quality_scorer.score_relevance(SPARSE)
        )

    def test_needs_no_nltk_corpora(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The scorer must not reach for a corpus.

        TextBlob's default tagger, tokenizer and noun-phrase extractor
        all download NLTK corpora at runtime. Only the bundled
        sentiment lexicon and the bundled Pattern tagger may be used,
        so a deployment never downloads anything to score a page. This
        test pins that: if the scorer ever reaches for
        ``nltk.data.find``, it fails here instead of in production.
        """
        import nltk.data

        def _no_corpora(*args: object, **kwargs: object) -> None:
            raise LookupError("no NLTK corpora are available here")

        monkeypatch.setattr(nltk.data, "find", _no_corpora)

        score = quality_scorer.score_relevance(REFERENCE)
        assert 0.0 <= score <= 1.0


@pytest.mark.unit
class TestRelevanceInTheReport:
    """The metric reaches the report, which is where a gate reads it."""

    def test_report_carries_a_relevance_metric(self) -> None:
        """``ContentQualityScorer.score`` surfaces the metric it declares."""
        report = quality_scorer.ContentQualityScorer().score(
            REFERENCE, content_id="doc-1"
        )
        names = [metric.name for metric in report.metrics]
        assert "relevance" in names
