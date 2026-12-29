"""Content quality scorer — readability, depth, completeness metrics.

Replaces the stub QualityEvaluator with real heuristic-based scoring.

Scoring dimensions:
- **Readability**: Extraction artifacts, sentence length, paragraph structure, jargon, formatting
- **Technical depth**: Reasoning, trade-offs, implications, prose/code quality
- **Completeness**: Topic coverage, prerequisites, next steps, examples

Thresholds (``QualityThresholds``; derived from the 54-sample corpus, see
the class docstring):
  overall < 0.67 → flag for review
  readability < 0.26 → flag for rewriting
  technical_depth < 0.27 → skip (low-value)
  completeness < 0.28 → flag for augmentation
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
import re
from typing import Any

from .code_precision import score_technical_precision

# ---------------------------------------------------------------------------
# Quality types (merged from quality_evaluator.py)
# ---------------------------------------------------------------------------


class QualityMetric(StrEnum):
    """Quality metric types.

    ``ACCURACY`` has no producer, and that is deliberate. The rubric's
    accuracy dimension asks whether a document's claims are factually
    right, and that needs a fact-checking service or a human judgement
    — not a lexical scorer. Its mechanical half, whether the code the
    document carries parses, is published as ``TECHNICAL_PRECISION``
    under a name that says which half it is.
    """

    READABILITY = "readability"
    COMPLETENESS = "completeness"
    ACCURACY = "accuracy"
    RELEVANCE = "relevance"
    TECHNICAL_PRECISION = "technical_precision"


@dataclass
class MetricScore:
    """Quality metric score."""

    name: str
    score: float
    description: str | None = None


@dataclass
class EvaluationReport:
    """Quality evaluation report."""

    content_id: str
    score: float
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    issues: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    metrics: list[MetricScore] = field(default_factory=list)


@dataclass
class QualityThresholds:
    """Configurable thresholds for quality decisions.

    Each default is the cut measured on the 54-sample corpus
    (``data/ml/content-quality-samples.jsonl``) that best reproduces the
    corpus's labels. "Low" means the dimension's own human score of 1-2 for
    the three metric thresholds and the corpus aggregate label for
    ``overall_flag``; agreement was measured with
    ``scripts/measure-quality-signals.py``'s scoring functions.

    - ``overall_flag = 0.67``: the re-weighted overall (readability 0.42,
      depth 0.39, completeness 0.19) best separates the 22 not-good samples
      from the 32 good ones for any cut in 0.6535-0.6912, reproducing 47/54
      labels (the old 0.70 reproduces 45/54); 0.67 is that interval's
      midpoint.
    - ``readability_rewrite = 0.26``: the two samples labelled readability
      1-2 both score 0.200, and the lowest readability >= 3 sample scores
      0.325, so any cut in (0.200, 0.325) reproduces all 54 dimension
      labels; 0.26 is the midpoint.
    - ``technical_depth_skip = 0.27``: depth 1-2 (n=15) overlaps depth >= 3
      (n=39); the best-fitting cuts reproduce 49/54 labels (the old 0.40
      reproduces 46/54), and 0.27 lies in the top interval (0.257-0.278).
    - ``completeness_augment = 0.28``: completeness 1-2 (n=12) overlaps
      the >= 3 band through the whole range; the best-fitting cuts
      reproduce 44/54 labels (0.23-0.335, midpoint 0.28) and catch only
      the two lowest samples -- the metric is weak, as its 0.19 overall
      weight reflects.
    """

    overall_flag: float = 0.67
    readability_rewrite: float = 0.26
    technical_depth_skip: float = 0.27
    completeness_augment: float = 0.28

    def should_flag(self, report: EvaluationReport) -> tuple[bool, str]:
        """Check if content should be flagged.

        Returns:
            (flagged, reason) tuple.
        """
        metrics = {m.name: m.score for m in report.metrics}

        overall = report.score
        if overall < self.overall_flag:
            return (
                True,
                f"Overall score {overall:.2f} below threshold {self.overall_flag}",
            )

        readability = metrics.get(QualityMetric.READABILITY.value, 1.0)
        if readability < self.readability_rewrite:
            return (
                True,
                f"Readability {readability:.2f} below threshold {self.readability_rewrite}",
            )

        depth = metrics.get("technical_depth", 1.0)
        if depth < self.technical_depth_skip:
            return (
                True,
                f"Technical depth {depth:.2f} below threshold {self.technical_depth_skip}",
            )

        completeness = metrics.get(QualityMetric.COMPLETENESS.value, 1.0)
        if completeness < self.completeness_augment:
            return (
                True,
                f"Completeness {completeness:.2f} below threshold {self.completeness_augment}",
            )

        return False, ""


def _score_sentence_length(text: str) -> float:
    """Score based on average sentence length. Best ≤ 25 words."""
    sentences = re.split(r"[.!?]+", text)
    sentences = [s.strip() for s in sentences if s.strip()]
    if not sentences:
        return 0.0

    avg_len = sum(len(s.split()) for s in sentences) / len(sentences)
    # Ideal: 15–25 words. Score degrades above 35.
    if avg_len <= 25:
        return 1.0
    if avg_len <= 35:
        return 1.0 - (avg_len - 25) / 20.0
    return max(0.0, 0.5 - (avg_len - 35) / 40.0)


def _score_paragraph_structure(text: str) -> float:
    """Score based on paragraph length. Best ≤ 5 sentences."""
    paragraphs = [p for p in text.split("\n\n") if p.strip()]
    if not paragraphs:
        return 0.5

    good = 0
    for para in paragraphs:
        sent_count = len([s for s in re.split(r"[.!?]+", para) if s.strip()])
        if sent_count <= 5:
            good += 1

    return good / len(paragraphs)


def _score_jargon(text: str) -> float:
    """Score based on whether technical terms seem contextualized.

    Penalizes dense jargon without surrounding explanatory text.
    """
    # Common tech patterns that indicate jargon
    jargon_patterns = [
        r"\b[A-Z]{2,}\b",  # Acronyms
        r"\b[a-z]+(?:_[a-z]+)+\b",  # snake_case terms
        r"\b(?:implement|configure|deploy|orchestrate|provision)\b",
    ]
    jargon_count = sum(len(re.findall(p, text)) for p in jargon_patterns)
    word_count = len(text.split())

    if word_count == 0:
        return 0.5

    jargon_ratio = jargon_count / word_count
    # Up to 5% jargon is fine; above 10% is penalized
    if jargon_ratio <= 0.05:
        return 1.0
    if jargon_ratio <= 0.10:
        return 0.8
    return max(0.2, 1.0 - jargon_ratio * 5)


def _score_formatting(text: str) -> float:
    """Score based on use of headers, lists, code blocks."""
    has_headers = bool(re.search(r"^#+\s", text, re.MULTILINE))
    has_lists = bool(re.search(r"^\s*[-*]\s", text, re.MULTILINE))
    has_code = bool(re.search(r"```", text)) or bool(re.search(r"`[^`]+`", text))

    score = 0.3  # baseline
    if has_headers:
        score += 0.25
    if has_lists:
        score += 0.25
    if has_code:
        score += 0.20
    return min(1.0, score)


#: Boilerplate phrases that mark navigation, cookie or footer residue in an
#: extracted page (the rubric's band 2: "heavy extraction artifacts dominate
#: the text (nav menus, cookie consent text, CSS class names)").
_READABILITY_BOILERPLATE_PATTERNS: tuple[str, ...] = (
    r"\baccept cookies?\b",
    r"\bprivacy policy\b",
    r"\bsign in\b",
    r"\bskip to content\b",
    r"\ball rights reserved\b",
    r"\bsubscribe\b",
    r"\bnewsletter\b",
    r"\badvertisement\b",
    r"\bcookie\b",
)

#: HTML and CSS residue left by extraction.
_READABILITY_ARTIFACT_PATTERNS: tuple[str, ...] = (
    'class="',
    'style="',
    r"\bpx;",
    r"rgba\(",
    r"<div\b",
    r"<span\b",
    r"<a href",
    r"&nbsp;",
)

#: The weight of one link (markdown link or bare URL) in the extraction-noise
#: rate, relative to one boilerplate, artifact or repeated-heading hit.
_READABILITY_LINK_WEIGHT = 0.3

#: The extraction-noise rate, in weighted hits per 100 words, at which the
#: extraction-cleanliness sub-score reaches 0.0.
_READABILITY_NOISE_ZERO_RATE = 2.0


def _score_extraction_cleanliness(text: str) -> float:
    """Score how free of extraction artifacts the text is.

    The rubric's readability bands are defined mostly by extraction
    cleanliness: band 2 is "heavy extraction artifacts dominate the text
    (nav menus, cookie consent text, CSS class names)", and the other
    readability sub-scores carried no signal for it.

    Args:
        text: Content to score.

    Returns:
        1.0 when the text carries no boilerplate, HTML or CSS residue, links
        or repeated headings; lower as the weighted noise rate (hits per 100
        words) rises; 0.0 at ``_READABILITY_NOISE_ZERO_RATE`` or more.
    """
    words = len(text.split())
    if words == 0:
        return 1.0

    boilerplate = sum(
        len(re.findall(pattern, text, re.IGNORECASE))
        for pattern in _READABILITY_BOILERPLATE_PATTERNS
    )
    artifacts = sum(
        len(re.findall(pattern, text, re.IGNORECASE))
        for pattern in _READABILITY_ARTIFACT_PATTERNS
    )
    links = len(re.findall(r"\[[^\]]+\]\([^)]+\)", text)) + len(
        re.findall(r"https?://", text)
    )
    headings = [
        h.strip().lower() for h in re.findall(r"^#+\s*(.+)$", text, re.MULTILINE)
    ]
    repeated_headings = sum(
        count - 1 for count in Counter(headings).values() if count > 1
    )
    noise_rate = (
        100.0
        * (
            boilerplate
            + artifacts
            + repeated_headings
            + _READABILITY_LINK_WEIGHT * links
        )
        / words
    )
    return max(0.0, 1.0 - noise_rate / _READABILITY_NOISE_ZERO_RATE)


#: Weights of the readability sub-scores. The extraction-cleanliness sub-score
#: carries a quarter because the rubric's bands are defined mostly by it; the
#: sentence, paragraph, jargon and formatting sub-scores share the rest. The
#: equal quarter each sub-score had before crowded every document into the top
#: bands (41 of 54 corpus samples in bucket 5).
_READABILITY_EXTRACTION_WEIGHT = 0.25
_READABILITY_SENTENCE_WEIGHT = 0.20
_READABILITY_PARAGRAPH_WEIGHT = 0.20
_READABILITY_JARGON_WEIGHT = 0.20
_READABILITY_FORMATTING_WEIGHT = 0.15

#: Corpus-anchored band edges for the weighted readability signal. Measured on
#: the 54-sample corpus (``data/ml/content-quality-samples.jsonl``): the raw
#: signal's 2nd percentile is 0.655533 and its 92nd percentile is 0.992941.
#: Values at or below the low edge map to the 0.20 floor, values at or above
#: the high edge to 1.0, and the span stretches linearly across the scale. On
#: the corpus that yields buckets {1: 2, 2: 2, 3: 3, 4: 24, 5: 23} (top bucket
#: 23/54, inside the relaxed one-half cap), human readability correlation
#: +0.816, and aggregate label agreement 25/54.
_READABILITY_RAW_BAND_LOW = 0.655533
_READABILITY_RAW_BAND_HIGH = 0.992941
_READABILITY_FLOOR = 0.20


# Implements: REQ-READDEPTH-001, REQ-READDEPTH-003
def score_readability(text: str) -> float:
    """Compute readability score (0.0-1.0).

    The score is a weighted mean of five sub-scores -- extraction
    cleanliness, sentence length, paragraph structure, jargon and
    formatting -- mapped through corpus-anchored band edges so the
    operating band spans the rubric's 1-5 scale.
    """
    if not text.strip():
        return 0.0
    raw = (
        _READABILITY_EXTRACTION_WEIGHT * _score_extraction_cleanliness(text)
        + _READABILITY_SENTENCE_WEIGHT * _score_sentence_length(text)
        + _READABILITY_PARAGRAPH_WEIGHT * _score_paragraph_structure(text)
        + _READABILITY_JARGON_WEIGHT * _score_jargon(text)
        + _READABILITY_FORMATTING_WEIGHT * _score_formatting(text)
    )
    span = _READABILITY_RAW_BAND_HIGH - _READABILITY_RAW_BAND_LOW
    normalised = max(0.0, min(1.0, (raw - _READABILITY_RAW_BAND_LOW) / span))
    return _READABILITY_FLOOR + (1.0 - _READABILITY_FLOOR) * normalised


#: Distinct cue families at which a depth criterion fills its component.
#: The rubric's band 5 explains why, compares alternatives, and discusses
#: consequences and limits; three distinct phrases fill the component,
#: while repeated or overlapping phrases cannot saturate it.
_DEPTH_DISTINCT_CUES_PER_FULL_SCORE = 3.0
_DEPTH_PROSE_WORDS_PER_FULL_SCORE = 1000.0

_REASONING_PATTERNS: tuple[str, ...] = (
    r"\bbecause\b",
    r"\bso that\b",
    r"\bthe reason\b",
    r"\b(?:which is )?why\b",
    r"\btherefore\b",
    r"\bthus\b",
    r"\bhence\b",
    r"\bsince\b",
    r"\b(?:which )?means(?: that)?\b",
    r"\bin order to\b",
    r"\bthe key insight\b",
)

_TRADEOFF_PATTERNS: tuple[str, ...] = (
    r"\brather than\b",
    r"\binstead of\b",
    r"\bdownside\b",
    r"\bcompared to\b",
    r"\bon the other hand\b",
    r"\btrade-?offs?\b",
    r"\bversus\b",
    r"\bvs\.?\b",
    r"\balternatives?\b",
    r"\bunlike\b",
    r"\bin contrast\b",
    r"\bpros and cons\b",
)

_CONSEQUENCE_PATTERNS: tuple[str, ...] = (
    r"\bleads? to\b",
    r"\bresults? in\b",
    r"\bconsequences?\b",
    r"\bcauses?\b",
    r"\blatency\b",
    r"\boverhead\b",
)

_LIMITATION_PATTERNS: tuple[str, ...] = (
    r"\bunless\b",
    r"\bexcept\b",
    r"\bcaveats?\b",
    r"\bedge cases?\b",
    r"\blimitations?\b",
    r"\bonly if\b",
    r"\bfails?\b",
    r"\bfailure\b",
    r"\bbounds?\b",
    r"\bconstraints?\b",
    r"\bdoes not work\b",
    r"\bcannot be\b",
)

_IMPLICATION_PATTERNS = _CONSEQUENCE_PATTERNS + _LIMITATION_PATTERNS


def _matched_cue_families(text: str, patterns: tuple[str, ...]) -> set[int]:
    """Return indices of cue families matched without overlapping spans.

    One alternation pass scans the text left to right with longer
    patterns first, so a phrase containing another pattern claims the
    span and the shorter pattern cannot count it again. A repeated
    phrase maps to the same family index once, and matching is linear
    in the number of cue occurrences.

    Args:
        text: Content to inspect.
        patterns: Regexes that identify cues for one criterion.

    Returns:
        The distinct cue-family indices found in the text.
    """
    if not patterns:
        return set()
    ordered = sorted(
        range(len(patterns)), key=lambda index: len(patterns[index]), reverse=True
    )
    group_families = {f"p{position}": index for position, index in enumerate(ordered)}
    alternation = "|".join(
        f"(?P<p{position}>{patterns[index]})" for position, index in enumerate(ordered)
    )
    families: set[int] = set()
    for match in re.finditer(alternation, text, re.IGNORECASE):
        group_name = match.lastgroup
        if group_name is not None:
            families.add(group_families[group_name])
    return families


def _marker_cue_score(text: str, patterns: tuple[str, ...]) -> float:
    """Score one depth criterion from distinct non-overlapping cue phrases.

    Args:
        text: Content to score.
        patterns: Regexes that identify cues for this criterion.

    Returns:
        A score between 0.0 and 1.0, filled by three distinct cue
        families; repeated or overlapping phrases cannot fill it.
    """
    families = _matched_cue_families(text, patterns)
    return min(1.0, len(families) / _DEPTH_DISTINCT_CUES_PER_FULL_SCORE)


def _score_reasoning(text: str) -> float:
    """Score causal reasoning cues and their distinct phrasing."""
    return _marker_cue_score(text, _REASONING_PATTERNS)


def _score_tradeoffs(text: str) -> float:
    """Score trade-off and comparison cues and their phrasing."""
    return _marker_cue_score(text, _TRADEOFF_PATTERNS)


def _score_implications(text: str) -> float:
    """Score consequence and limitation cues and their phrasing."""
    return _marker_cue_score(text, _IMPLICATION_PATTERNS)


def _fenced_code_blocks(text: str) -> list[str]:
    """Return the document's fenced code blocks."""
    return re.findall(r"```[\s\S]*?```", text)


def _score_code_quality(text: str) -> float:
    """Score code blocks for real handling constructs and documentation.

    Scoring is document-level presence rather than per-block averaging:
    no fenced code, or only bare code, floors at the neutral 0.5
    baseline; any block with a handling construct adds 0.25 and any
    block with a comment or docstring adds 0.25, so both halves reach
    1.0 and appending a bare block never lowers the sub-score.
    Handling detection strips docstrings, C-style ``/* ... */`` block
    comments, and ``#`` or ``//`` line comments first, so one comment
    cannot satisfy the handling half.
    """
    blocks = _fenced_code_blocks(text)
    if not blocks:
        return 0.5
    handled = False
    commented = False
    for block in blocks:
        stripped = re.sub(r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'', " ", block)
        stripped = re.sub(r"/\*[\s\S]*?\*/", " ", stripped)
        stripped = re.sub(r"#[^\n]*|//[^\n]*", " ", stripped)
        handled = handled or bool(
            re.search(
                r"\b(?:try|except|catch|raise|throw|assert|guard|check)\b",
                stripped,
                re.IGNORECASE,
            )
        )
        commented = commented or bool(
            re.search(r"(^|\s)(?:#|//|/\*)", block, re.MULTILINE)
            or '"""' in block
            or "'''" in block
        )
    return 0.5 + (0.25 if handled else 0.0) + (0.25 if commented else 0.0)


def _score_explanatory_substance(text: str) -> float:
    """Score prose-to-code balance, prose breadth, and code quality."""
    total_words = len(text.split())
    prose_words = len(re.sub(r"```[\s\S]*?```", " ", text).split())
    prose_ratio = prose_words / total_words if total_words else 0.0
    prose_breadth = min(1.0, prose_words / _DEPTH_PROSE_WORDS_PER_FULL_SCORE)
    return 0.40 * prose_ratio + 0.40 * prose_breadth + 0.20 * _score_code_quality(text)


def score_technical_depth(text: str) -> float:
    """Compute technical depth score (0.0–1.0).

    # Implements: REQ-READDEPTH-002

    Counts four lexical sub-scores against the rubric's depth criteria:

    - **Reasoning (0.30)**: causal and explanatory cues such as
      "because", "so that", "the reason", "which is why", "therefore",
      "since", and "means that".
    - **Trade-offs and comparisons (0.25)**: "rather than",
      "instead of", "downside", "compared to", "on the other hand",
      "trade-off", and "alternative".
    - **Consequences and limitations (0.25)**: consequence cues such
      as "leads to", "results in", "consequence", "latency", and
      "overhead", plus limit cues such as "unless", "caveat",
      "edge case", "only if", "failure", and "constraint".
    - **Explanatory substance (0.20)**: prose-to-code word ratio
      (0.40 of the sub-score), prose breadth saturating at 1,000 words
      (0.40), and code quality from handling constructs (try/except/
      raise/assert/guard/check) or comments/docstrings in fenced
      blocks (0.20; prose-only and bare-code documents floor at 0.5,
      with up to 0.5 more for document-level evidence). Handling
      strips docstrings and C-style, hash, and slash comments first,
      so one comment cannot satisfy both halves, and presence-based
      aggregation makes appending a bare block monotonic.

    Each cue sub-score counts distinct matched cue families in
    non-overlapping spans; three distinct phrases fill the component.
    Repeated or overlapping phrases cannot saturate it, so keyword
    stuffing cannot carry the metric.
    """
    if not text.strip():
        return 0.0
    s1 = _score_reasoning(text)
    s2 = _score_tradeoffs(text)
    s3 = _score_implications(text)
    s4 = _score_explanatory_substance(text)
    return 0.30 * s1 + 0.25 * s2 + 0.25 * s3 + 0.20 * s4


def _score_topic_coverage(text: str) -> float:
    """Score based on text length and section structure."""
    word_count = len(text.split())
    sections = len(re.findall(r"^#+\s", text, re.MULTILINE))

    # Length score
    if word_count < 50:
        length_score = 0.1
    elif word_count < 200:
        length_score = 0.5
    elif word_count < 1000:
        length_score = 0.8
    else:
        length_score = 1.0

    # Section score
    if sections == 0:
        section_score = 0.3
    elif sections <= 3:
        section_score = 0.7
    else:
        section_score = 1.0

    return 0.5 * length_score + 0.5 * section_score


def _score_prerequisites(text: str) -> float:
    """Score based on prerequisites/requirements mentions."""
    prereq_patterns = [
        r"\bprerequisite\b",
        r"\brequir(?:e|meant)\b",
        r"\bdepend(?:enc(?:y|ies))?\b",
        r"\binstall\b",
        r"\bsetup\b",
        r"\bconfigure\b",
        r"\bbefore you\b",
        r"\bfirst\b",
    ]
    matches = sum(len(re.findall(p, text, re.IGNORECASE)) for p in prereq_patterns)
    if matches == 0:
        return 0.1
    if matches <= 2:
        return 0.5
    if matches <= 5:
        return 0.8
    return 1.0


def _score_next_steps(text: str) -> float:
    """Score based on follow-up / next step references."""
    next_patterns = [
        r"\bnext\b",
        r"\bfollow\b",
        r"\bsee also\b",
        r"\bfor more\b",
        r"\breference\b",
        r"\bdocs\b",
        r"\bhttp[s]?://\b",
        r"\bfurther\b",
        r"\bcontinue\b",
    ]
    matches = sum(len(re.findall(p, text, re.IGNORECASE)) for p in next_patterns)
    if matches == 0:
        return 0.1
    if matches <= 2:
        return 0.5
    if matches <= 5:
        return 0.8
    return 1.0


def _score_examples(text: str) -> float:
    """Score based on worked examples."""
    example_patterns = [
        r"\bexample\b",
        r"\be\.g\.",
        r"\bsample\b",
        r"\bdemo\b",
        r"\btutorial\b",
    ]
    matches = sum(len(re.findall(p, text, re.IGNORECASE)) for p in example_patterns)
    code_blocks = len(re.findall(r"```[\s\S]*?```", text))

    example_score = min(1.0, matches / 3.0) if matches > 0 else 0.1
    code_score = min(1.0, code_blocks / 2.0) if code_blocks > 0 else 0.1

    return 0.5 * example_score + 0.5 * code_score


def score_completeness(text: str) -> float:
    """Compute completeness score (0.0–1.0)."""
    if not text.strip():
        return 0.0
    s1 = _score_topic_coverage(text)
    s2 = _score_prerequisites(text)
    s3 = _score_next_steps(text)
    s4 = _score_examples(text)
    return 0.30 * s1 + 0.25 * s2 + 0.25 * s3 + 0.20 * s4


#: Copular assertions per 100 words at which a document scores 1.0 on
#: assertion density. Measured against the labelled corpus on
#: 2026-12-01: the highest-relevance samples assert something about a
#: noun between 0.60 and 0.93 times per 100 words, so one assertion per
#: hundred words is the rate of genuinely descriptive reference prose.
#: The metric is graded against this stated anchor rather than against a
#: constant fitted to hand-written samples.
ASSERTIONS_PER_FULL_SCORE = 1.0


def _count_copular_assertions(tags: list[tuple[str, str]]) -> int:
    """Count the places the text asserts something about a noun.

    A copular assertion is a noun, a verb, a determiner or a pronoun,
    and a noun or an adjective: "the cache provides a key", "the lookup
    returns a stored entry". The bundled Pattern tagger identifies the
    head noun and its complement, which a regex cannot do reliably.

    The verb is unrestricted. An earlier version of this metric counted
    only the six glossary verbs — *is*, *are*, *means*, *refers*,
    *denotes*, *describes* — and therefore measured glossary phrasing
    rather than reference material. Real documents assert things with
    other verbs ("the policy drops the oldest entry"), so the restricted
    form found almost nothing in them: across the labelled corpus it
    took two values, 0.00 for six of nine samples and 0.06–0.08 for the
    rest, which no rescale can turn into a discriminating signal.
    """
    count = 0
    for index, (_word, tag) in enumerate(tags):
        if not tag.startswith("NN"):
            continue
        if index + 3 >= len(tags):
            continue
        verb_tag = tags[index + 1][1]
        determiner_tag = tags[index + 2][1]
        complement_tag = tags[index + 3][1]
        if not verb_tag.startswith("VB"):
            continue
        if determiner_tag not in ("DT", "PRP"):
            continue
        if not complement_tag.startswith(("NN", "JJ")):
            continue
        count += 1
    return count


def score_relevance(text: str) -> float:
    """Compute retrievability score (0.0–1.0).

    # Implements: REQ-RELEVANCE-001
    # Implements: REQ-RELEVANCE-002

    The rubric defines RELEVANCE as "alignment with the knowledge base's
    target domains and utility for downstream RAG retrieval"
    (``docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md``). Domain alignment needs
    knowledge of the knowledge base, which a per-document scorer does
    not have, so this computes the retrievability half, from two lexical
    signals:

    - **Assertion density**: reference material says things about its
      nouns — "the cache provides a key", "the eviction policy drops the
      oldest entry". A navigation page or a marketing page asserts
      nothing. The measure is the number of copular assertions per 100
      words, against a stated anchor.
    - **Negativity**: an opinionated rant is not reference material.
      The bundled sentiment lexicon reports polarity directly.

    Only TextBlob's corpus-free surface is used — the bundled sentiment
    lexicon and the bundled Pattern tagger — so no NLTK corpora are
    downloaded and nothing reaches the network at runtime.

    The calibration is measured against the labelled corpus by
    ``scripts/measure-quality-signals.py``.

    Args:
        text: Content to score.

    Returns:
        A relevance score between 0.0 and 1.0.

    Raises:
        RuntimeError: If textblob is not installed. It ships in the
            ``content-ingest`` dependency group.
    """
    try:
        from textblob import TextBlob
        from textblob.en.taggers import PatternTagger
    except ImportError as e:
        raise RuntimeError(
            "textblob not installed. Install with: "
            "uv pip install 'textblob>=0.20.1' "
            "(or: uv sync --group content-ingest)"
        ) from e

    if not text.strip():
        return 0.0

    tags = PatternTagger().tag(text)
    assertions = _count_copular_assertions(tags)
    if assertions == 0:
        return 0.0

    words = max(1, len(text.split()))
    density = assertions / words * 100.0
    definitional = min(1.0, density / ASSERTIONS_PER_FULL_SCORE)

    # An opinionated rant reads negative where neutral reference prose
    # reads flat, so a quarter of a point of negativity is enough to take
    # most of the score away.
    polarity = TextBlob(text).sentiment.polarity
    negativity = min(1.0, max(0.0, -polarity) * 4.0)

    return round(definitional * (1.0 - negativity), 3)


# Implements: REQ-READDEPTH-004
#: Weights of the ``overall`` score, derived from each component's measured
#: reliability: its raw 0.0-1.0 Pearson correlation with the corpus label,
#: per annotator kind (``scripts/measure-quality-signals.py``, Phase 4
#: re-measurement 2026-12-28):
#:
#: - readability: +0.816 on the human slice; the synthetic readability
#:   labels do not track the metric (+0.198), so the human slice is its
#:   measured reliability.
#: - depth: +0.802 human, +0.728 synthetic -- both kinds count, mean 0.765.
#: - completeness: +0.332 human, +0.406 synthetic -- mean 0.369.
#:
#: Each weight is its reliability divided by their sum (0.816 + 0.765 +
#: 0.369 = 1.950): 0.418, 0.392, 0.189, rounded to 0.42, 0.39, 0.19 (sum
#: 1.00). Relevance is reported but not weighted: weighting it is a
#: non-goal of the relevance plan. On the corpus the old 0.40 depth /
#: 0.30 completeness weights scored a mean of 0.644 (variance 0.0341); the
#: derived weights score 0.666 (variance 0.033) -- a rise, inside the
#: 0.10 drift bound.
_OVERALL_READABILITY_WEIGHT = 0.42
_OVERALL_DEPTH_WEIGHT = 0.39
_OVERALL_COMPLETENESS_WEIGHT = 0.19


class ContentQualityScorer:
    """Heuristic-based content quality scorer.

    Replaces the stub QualityEvaluator with real metrics.

    Usage:
        scorer = ContentQualityScorer()
        report = scorer.score(markdown_text, content_id="doc-123")
        print(f"Overall: {report.score:.2f}")
        for m in report.metrics:
            print(f"  {m.name}: {m.score:.2f}")
    """

    def __init__(
        self,
        thresholds: QualityThresholds | None = None,
        max_history: int = 1000,
    ) -> None:
        """Initialize the scorer.

        Args:
            thresholds: The thresholds used by ``should_flag``. The
                defaults apply when none is given.
            max_history: How many scored documents to keep. The
                ingester holds one scorer for its whole run so the
                drift statistics cover the run, which means the history
                needs a ceiling or it grows with every document.
        """
        self.thresholds = thresholds or QualityThresholds()
        self._max_history = max(1, max_history)
        self._history: list[dict[str, Any]] = []

    def score(self, content: str, content_id: str = "unknown") -> EvaluationReport:
        """Score content quality across all dimensions.

        Args:
            content: Text content to evaluate
            content_id: Identifier for this content

        Returns:
            EvaluationReport with scores and flags
        """
        readability = score_readability(content)
        depth = score_technical_depth(content)
        completeness = score_completeness(content)
        relevance = score_relevance(content)
        precision = score_technical_precision(content)

        # RELEVANCE is reported but is NOT weighted into ``overall``:
        # weighting it is a non-goal of the relevance plan. The three
        # weights come from each component's measured reliability (see
        # the constants above), replacing the legacy 0.30/0.40/0.30 split
        # that put the largest weight on the weakest measurement.
        overall = (
            _OVERALL_READABILITY_WEIGHT * readability
            + _OVERALL_DEPTH_WEIGHT * depth
            + _OVERALL_COMPLETENESS_WEIGHT * completeness
        )

        metrics = [
            MetricScore(
                name=QualityMetric.READABILITY.value,
                score=round(readability, 3),
                description=(
                    "Content readability (extraction artifacts, sentence "
                    "length, structure, jargon, formatting)"
                ),
            ),
            MetricScore(
                name="technical_depth",
                score=round(depth, 3),
                description=(
                    "Technical depth (reasoning, trade-offs, implications, "
                    "prose and code quality)"
                ),
            ),
            MetricScore(
                name=QualityMetric.COMPLETENESS.value,
                score=round(completeness, 3),
                description="Content completeness (topic coverage, prerequisites, next steps, examples)",
            ),
            MetricScore(
                name=QualityMetric.RELEVANCE.value,
                score=round(relevance, 3),
                description="Retrievability (definitional density, objectivity)",
            ),
        ]

        # TECHNICAL_PRECISION is reported only when there is code to
        # measure. A document with no code is not imprecise, and a
        # document whose code cannot be parsed here is not evidence of
        # anything about its accuracy.
        if precision is not None:
            metrics.append(
                MetricScore(
                    name=QualityMetric.TECHNICAL_PRECISION.value,
                    score=round(precision, 3),
                    description=(
                        "Technical precision (share of the document's code "
                        "blocks that parse)"
                    ),
                )
            )

        issues: list[str] = []
        suggestions: list[str] = []

        flagged, reason = self.thresholds.should_flag(
            EvaluationReport(content_id=content_id, score=overall, metrics=metrics)
        )
        if flagged:
            issues.append(reason)

        if readability < self.thresholds.readability_rewrite:
            suggestions.append(
                "Consider shorter sentences, more headers, and code formatting"
            )
        if depth < self.thresholds.technical_depth_skip:
            suggestions.append(
                "Explain why, compare alternatives, and discuss trade-offs, "
                "consequences, and edge cases to increase technical depth"
            )
        if completeness < self.thresholds.completeness_augment:
            suggestions.append(
                "Add prerequisites section, examples, and next-step references"
            )
        if relevance < 0.30:
            suggestions.append(
                "Content reads as boilerplate or opinion rather than reference "
                "material; check that the page is the article and not its "
                "navigation chrome"
            )

        report = EvaluationReport(
            content_id=content_id,
            score=round(overall, 3),
            issues=issues,
            suggestions=suggestions,
            metrics=metrics,
        )

        self._history.append(
            {
                "content_id": content_id,
                "score": overall,
                "readability": readability,
                "technical_depth": depth,
                "completeness": completeness,
                "flagged": flagged,
                "timestamp": datetime.now(UTC).isoformat(),
            }
        )
        if len(self._history) > self._max_history:
            del self._history[: len(self._history) - self._max_history]

        return report

    def get_history(self) -> list[dict[str, Any]]:
        """Get scoring history for drift monitoring."""
        return list(self._history)

    def get_drift_stats(self) -> dict[str, Any]:
        """Compute drift statistics from scoring history.

        Returns mean and variance of overall scores for drift detection.
        """
        if not self._history:
            return {"count": 0, "mean": 0.0, "variance": 0.0}

        scores = [h["score"] for h in self.get_history()]
        mean = sum(scores) / len(scores)
        variance = sum((s - mean) ** 2 for s in scores) / len(scores)

        return {
            "count": len(scores),
            "mean": round(mean, 3),
            "variance": round(variance, 4),
            "min": round(min(scores), 3),
            "max": round(max(scores), 3),
        }

    def check_drift(
        self, baseline_mean: float, baseline_variance: float
    ) -> dict[str, Any]:
        """Check for drift from baseline statistics.

        Alerts when:
        - Mean overall score drops > 0.10 from baseline
        - Variance increases > 50% from baseline
        """
        stats = self.get_drift_stats()
        if stats["count"] == 0:
            return {"drift_detected": False, "reason": "No history data"}

        alerts: list[str] = []

        mean_drop = baseline_mean - stats["mean"]
        if mean_drop > 0.10:
            alerts.append(
                f"Mean dropped {mean_drop:.3f} from baseline {baseline_mean:.3f}"
            )

        if baseline_variance > 0 and stats["variance"] > baseline_variance * 1.5:
            alerts.append(
                f"Variance {stats['variance']:.4f} exceeds 1.5x baseline {baseline_variance:.4f}"
            )

        return {
            "drift_detected": len(alerts) > 0,
            "alerts": alerts,
            "current_stats": stats,
            "baseline_mean": baseline_mean,
            "baseline_variance": baseline_variance,
        }


__all__ = [
    "ContentQualityScorer",
    "EvaluationReport",
    "MetricScore",
    "QualityMetric",
    "QualityThresholds",
    "score_completeness",
    "score_readability",
    "score_relevance",
    "score_technical_depth",
]
