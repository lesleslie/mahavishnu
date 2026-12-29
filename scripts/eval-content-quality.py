#!/usr/bin/env python3
"""Evaluate content quality scores against a labeled JSONL dataset.

This script loads content quality samples from a JSONL file, validates the schema,
computes summary statistics, and prints a report. It is a starting point for
developing automated quality scoring that correlates with human labels.

Usage:
    uv run python scripts/eval-content-quality.py data/ml/content-quality-samples.jsonl
    uv run python scripts/eval-content-quality.py --help
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # The scorer is imported at runtime, inside the function that needs
    # it, so a deployment without it can still validate a corpus.
    from mahavishnu.ingesters.quality_scorer import ContentQualityScorer

DIMENSIONS = ["readability", "depth", "completeness", "accuracy", "relevance"]

#: The repository this script lives in. The corpus it evaluates by
#: default is resolved from here rather than from the working
#: directory, so the documented command reads the same file whatever
#: directory it is run from.
REPO_ROOT = Path(__file__).resolve().parents[1]

#: The corpus this repository ships with.
DEFAULT_CORPUS = REPO_ROOT / "data" / "ml" / "content-quality-samples.jsonl"

REQUIRED_FIELDS = {
    "id",
    "source",
    "source_type",
    "title",
    "content",
    "content_length",
    "word_count",
    "label",
    "scores",
    "annotator",
    "annotated_at",
    "notes",
}

VALID_LABELS = {"good", "acceptable", "poor"}
VALID_SOURCE_TYPES = {"webpage", "blog", "pdf", "epub", "markdown", "text"}

#: The rubric's thresholds for the mean of all five human dimension scores.
LABEL_THRESHOLDS = {"good": 4.0, "acceptable": 3.0, "poor": 0.0}

#: Weights of the scorer's ``overall`` score, mirrored here so the harness's
#: predicted label is the label the score the ingestion path reports implies.
#: Derived in ``mahavishnu/ingesters/quality_scorer.py`` from each
#: component's measured reliability: readability 0.42, depth 0.39,
#: completeness 0.19. Relevance is measured and reported, but not weighted
#: into ``overall`` (a non-goal of the relevance plan), so it is not
#: weighted here either. ``accuracy`` has no producer and is never scored.
OVERALL_WEIGHTS = {"readability": 0.42, "depth": 0.39, "completeness": 0.19}

#: Thresholds for the aggregate the scorer actually reports: the scored
#: dimensions weighted the way ``overall`` weights them (``OVERALL_WEIGHTS``;
#: ``accuracy`` has no producer, and relevance is not weighted). The band
#: edges are the corpus's own four-dimension label bands, derived from the
#: 54-sample corpus (``data/ml/content-quality-samples.jsonl``) on the four
#: measured human dimension scores: good spans 3.75-5.00, acceptable
#: 2.75-3.75, poor 1.00-2.50. Each boundary is the midpoint between the
#: bands' nearest edges: (3.75 + 3.75) / 2 = 3.75 and (2.50 + 2.75) / 2 =
#: 2.625. The four-dimension human mean reproduces 52/54 corpus labels with
#: these thresholds (49/54 at the five-dimension rule); applied to the
#: weighted automated aggregate from 2026-12-28 they reproduce 35/54
#: corpus labels (25/54 under the former equal four-dimension mean).
MEASURED_LABEL_THRESHOLDS = {"good": 3.75, "acceptable": 2.625, "poor": 0.0}


# ---------------------------------------------------------------------------
# Dimension sources
# ---------------------------------------------------------------------------

#: The rubric's dimensions, each mapped to the scorer metric that
#: produces it. ``accuracy`` maps to ``None``: whether a claim is
#: factually right needs a fact-checking service or a human judgement,
#: so the harness reports it as unmeasured rather than filling it with
#: a constant.
DIMENSION_METRIC: dict[str, str | None] = {
    "readability": "readability",
    "depth": "technical_depth",
    "completeness": "completeness",
    "accuracy": None,
    "relevance": "relevance",
}


def automated_scores(
    sample: dict, scorer: ContentQualityScorer
) -> dict[str, int | None]:
    """The automated 1-5 scores for one sample.

    Every dimension is read from the shipped scorer, so the harness
    measures what the ingestion path measures. A dimension with no
    producer comes back as ``None``.

    Args:
        sample: One sample record.
        scorer: The ``ContentQualityScorer`` to read the metrics from.

    Returns:
        A mapping of rubric dimension to 1-5 score, with ``None`` for a
        dimension nothing measures.
    """
    report = scorer.score(sample.get("content", ""), content_id=sample.get("id", "?"))
    metrics = {metric.name: metric.score for metric in report.metrics}

    scores: dict[str, int | None] = {}
    for dimension, metric_name in DIMENSION_METRIC.items():
        if metric_name is None or metric_name not in metrics:
            scores[dimension] = None
            continue
        scores[dimension] = round(metrics[metric_name] * 5)
    return scores


def label_for_mean(mean: float, thresholds: dict[str, float] | None = None) -> str:
    """The aggregate label a mean of dimension scores implies.

    Args:
        mean: The mean of the 1-5 dimension scores.
        thresholds: The thresholds to compare against; defaults to the
            five-dimension ``LABEL_THRESHOLDS``.

    Returns:
        ``"good"``, ``"acceptable"`` or ``"poor"``.
    """
    active = LABEL_THRESHOLDS if thresholds is None else thresholds
    if mean >= active["good"]:
        return "good"
    if mean >= active["acceptable"]:
        return "acceptable"
    return "poor"


def predicted_label(scores: dict[str, int | None]) -> str:
    """The aggregate label implied by the scorer's ``overall`` weighting.

    The scored dimensions are combined with the same reliability weights
    the scorer's ``overall`` uses (``OVERALL_WEIGHTS``), rescaled over
    whichever weighted dimensions are measured. A dimension nothing
    measured is left out rather than counted as a constant: a constant
    moves every sample's mean by the same amount, and moves every label
    with it. Dimensions not in ``OVERALL_WEIGHTS`` (relevance) are
    reported but not weighted into ``overall``, so they are not weighted
    here either. The weighted mean is compared with the thresholds
    derived for the measured dimensions.

    Args:
        scores: The automated scores for one sample.

    Returns:
        ``"good"``, ``"acceptable"`` or ``"poor"``.
    """
    measured = {
        dimension: value
        for dimension, value in scores.items()
        if value is not None and dimension in OVERALL_WEIGHTS
    }
    if not measured:
        return "unknown"

    total_weight = sum(OVERALL_WEIGHTS[dimension] for dimension in measured)
    mean = (
        sum(OVERALL_WEIGHTS[dimension] * value for dimension, value in measured.items())
        / total_weight
    )
    return label_for_mean(mean, MEASURED_LABEL_THRESHOLDS)


def flag_label_mismatches(samples: list[dict]) -> list[str]:
    """Samples whose dimension scores disagree with their aggregate label.

    The aggregate label is the mean of the five human dimension
    scores, so a sample whose label is not the one its own scores
    imply is either mislabelled or mis-scored. Either way it is worth
    a second pair of eyes.

    Args:
        samples: Loaded sample records.

    Returns:
        The ids of the samples that disagree.
    """
    flagged: list[str] = []
    for sample in samples:
        scores = sample.get("scores", {})
        values = [scores.get(dimension) for dimension in DIMENSIONS]
        if any(value is None for value in values):
            continue
        numeric = [float(value) for value in values if value is not None]
        mean = sum(numeric) / len(numeric)
        if label_for_mean(mean) != sample.get("label"):
            flagged.append(sample.get("id", "?"))
    return flagged


def flag_missing_justification(samples: list[dict]) -> list[str]:
    """Samples whose scores are all perfect and whose notes say nothing.

    Every dimension at 5 with no justification is the shape of a
    sample nobody read closely.

    Args:
        samples: Loaded sample records.

    Returns:
        The ids of the samples that lack a justification.
    """
    flagged: list[str] = []
    for sample in samples:
        scores = sample.get("scores", {})
        values = [scores.get(dimension) for dimension in DIMENSIONS]
        if any(value is None for value in values):
            continue
        if not all(value == 5 for value in values):
            continue
        if not (sample.get("notes") or "").strip():
            flagged.append(sample.get("id", "?"))
    return flagged


# ---------------------------------------------------------------------------
# Data loading and validation
# ---------------------------------------------------------------------------


def load_samples(path: Path) -> list[dict]:
    """Load JSONL samples from a file.

    Args:
        path: Path to the JSONL file.

    Returns:
        List of parsed JSON objects.

    Raises:
        SystemExit: If the file cannot be read or parsed.
    """
    samples: list[dict] = []
    errors: list[str] = []

    if not path.exists():
        print(f"Error: file not found: {path}", file=sys.stderr)
        sys.exit(1)

    with open(path, encoding="utf-8") as f:
        for line_num, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                sample = json.loads(line)
                samples.append(sample)
            except json.JSONDecodeError as e:
                errors.append(f"  Line {line_num}: JSON parse error: {e}")

    if errors:
        print("JSON parse errors:", file=sys.stderr)
        for err in errors:
            print(err, file=sys.stderr)

    if not samples:
        print(f"Error: no valid samples found in {path}", file=sys.stderr)
        sys.exit(1)

    return samples


def validate_sample(sample: dict, line_num: int) -> list[str]:
    """Validate a single sample against the schema.

    Args:
        sample: Parsed JSON object.
        line_num: Line number (for error messages).

    Returns:
        List of validation error messages (empty if valid).
    """
    issues: list[str] = []

    # Check required fields
    missing = REQUIRED_FIELDS - set(sample.keys())
    if missing:
        issues.append(f"  Line {line_num}: missing fields: {sorted(missing)}")

    # Check label
    label = sample.get("label")
    if label and label not in VALID_LABELS:
        issues.append(
            f"  Line {line_num}: invalid label '{label}', expected one of {VALID_LABELS}"
        )

    # Check source_type
    source_type = sample.get("source_type")
    if source_type and source_type not in VALID_SOURCE_TYPES:
        issues.append(
            f"  Line {line_num}: invalid source_type '{source_type}', "
            f"expected one of {VALID_SOURCE_TYPES}"
        )

    # Check scores
    scores = sample.get("scores")
    if isinstance(scores, dict):
        missing_dims = set(DIMENSIONS) - set(scores.keys())
        if missing_dims:
            issues.append(
                f"  Line {line_num}: missing score dimensions: {sorted(missing_dims)}"
            )
        for dim, val in scores.items():
            if not isinstance(val, int) or not 1 <= val <= 5:
                issues.append(
                    f"  Line {line_num}: scores.{dim}={val} is not an integer in [1, 5]"
                )
    elif scores is not None:
        issues.append(
            f"  Line {line_num}: 'scores' must be a dict, got {type(scores).__name__}"
        )

    # Check label/scores consistency
    if isinstance(scores, dict) and label:
        mean_score = sum(scores.get(d, 0) for d in DIMENSIONS) / len(DIMENSIONS)
        if label == "good" and mean_score < 4.0:
            issues.append(
                f"  Line {line_num}: label='good' but mean score={mean_score:.1f} (< 4.0)"
            )
        elif label == "acceptable" and (mean_score < 3.0 or mean_score >= 4.0):
            issues.append(
                f"  Line {line_num}: label='acceptable' but mean score={mean_score:.1f} "
                f"(not in [3.0, 4.0))"
            )
        elif label == "poor" and mean_score >= 3.0:
            issues.append(
                f"  Line {line_num}: label='poor' but mean score={mean_score:.1f} (>= 3.0)"
            )

    return issues


# ---------------------------------------------------------------------------
# Analysis and reporting
# ---------------------------------------------------------------------------


def compute_statistics(samples: list[dict]) -> dict:
    """Compute summary statistics for the dataset.

    Args:
        samples: Validated sample list.

    Returns:
        Dictionary with summary statistics.
    """
    stats: dict = {
        "total": len(samples),
        "label_distribution": Counter(),
        "source_type_distribution": Counter(),
        "dimension_means": dict.fromkeys(DIMENSIONS, 0.0),
        "dimension_counts": dict.fromkeys(DIMENSIONS, 0),
        "has_code_count": 0,
        "mean_word_count": 0.0,
        "mean_content_length": 0.0,
        "label_mean_scores": {
            label: dict.fromkeys(DIMENSIONS, 0.0) for label in VALID_LABELS
        },
        "label_counts": dict.fromkeys(VALID_LABELS, 0),
    }

    for sample in samples:
        stats["label_distribution"][sample.get("label", "unknown")] += 1
        stats["source_type_distribution"][sample.get("source_type", "unknown")] += 1
        stats["mean_word_count"] += sample.get("word_count", 0)
        stats["mean_content_length"] += sample.get("content_length", 0)

        if sample.get("has_code"):
            stats["has_code_count"] += 1

        scores = sample.get("scores", {})
        label = sample.get("label", "unknown")
        stats["label_counts"][label] = stats["label_counts"].get(label, 0) + 1

        for dim in DIMENSIONS:
            val = scores.get(dim)
            if val is not None:
                stats["dimension_means"][dim] += val
                stats["dimension_counts"][dim] += 1
                if label in stats["label_mean_scores"]:
                    stats["label_mean_scores"][label][dim] += val

    n = stats["total"]
    if n > 0:
        stats["mean_word_count"] /= n
        stats["mean_content_length"] /= n
        for dim in DIMENSIONS:
            if stats["dimension_counts"][dim] > 0:
                stats["dimension_means"][dim] /= stats["dimension_counts"][dim]
        for label in VALID_LABELS:
            count = stats["label_counts"].get(label, 0)
            if count > 0:
                for dim in DIMENSIONS:
                    stats["label_mean_scores"][label][dim] /= count

    return stats


def print_report(samples: list[dict], stats: dict) -> None:
    """Print a formatted summary report.

    Args:
        samples: Validated sample list.
        stats: Computed statistics.
    """
    n = stats["total"]

    print()
    print("=" * 70)
    print("  Content Quality Evaluation Report")
    print("=" * 70)
    print()

    # Dataset overview
    print(f"  Total samples:  {n}")
    print(
        f"  Code-heavy:     {stats['has_code_count']} ({100 * stats['has_code_count'] / n:.0f}%)"
    )
    print(f"  Avg word count: {stats['mean_word_count']:.0f}")
    print(f"  Avg content:    {stats['mean_content_length']:.0f} chars")
    print()

    # Label distribution
    print("  Label Distribution:")
    print("  " + "-" * 40)
    for label in ["good", "acceptable", "poor"]:
        count = stats["label_distribution"].get(label, 0)
        pct = 100 * count / n if n > 0 else 0
        bar = "█" * int(pct / 5) + "░" * (20 - int(pct / 5))
        symbol = {"good": "✅", "acceptable": "⚠️ ", "poor": "❌"}.get(label, "?")
        print(f"  {symbol} {label:<12} {count:>3} ({pct:>5.1f}%) {bar}")
    print()

    # Source type distribution
    print("  Source Types:")
    print("  " + "-" * 40)
    for stype, count in stats["source_type_distribution"].most_common():
        pct = 100 * count / n if n > 0 else 0
        print(f"  {stype:<12} {count:>3} ({pct:>5.1f}%)")
    print()

    # Dimension scores
    print("  Dimension Score Averages (human labels):")
    print("  " + "-" * 40)
    header = f"  {'Dimension':<15} {'Mean':>5}  {'Good':>5}  {'Acc':>5}  {'Poor':>5}"
    print(header)
    print("  " + "-" * len(header.lstrip()))
    for dim in DIMENSIONS:
        overall = stats["dimension_means"][dim]
        good_mean = stats["label_mean_scores"].get("good", {}).get(dim, 0)
        acc_mean = stats["label_mean_scores"].get("acceptable", {}).get(dim, 0)
        poor_mean = stats["label_mean_scores"].get("poor", {}).get(dim, 0)
        print(
            f"  {dim:<15} {overall:>5.2f}  {good_mean:>5.2f}  {acc_mean:>5.2f}  {poor_mean:>5.2f}"
        )
    print()

    # Per-sample detail table
    print("  Per-Sample Scores:")
    print("  " + "-" * 78)
    header = (
        f"  {'ID':<26} {'Label':<12} "
        + " ".join(f"{d[:3].upper():>4}" for d in DIMENSIONS)
        + f"  {'Mean':>5}"
    )
    print(header)
    print("  " + "-" * len(header.lstrip()))

    for sample in samples:
        sid = sample.get("id", "?")[:24]
        label = sample.get("label", "?")
        scores = sample.get("scores", {})
        dim_vals = [scores.get(d, 0) for d in DIMENSIONS]
        mean_val = sum(dim_vals) / len(dim_vals) if dim_vals else 0
        dim_str = " ".join(f"{v:>4}" for v in dim_vals)
        print(f"  {sid:<26} {label:<12} {dim_str}  {mean_val:>5.2f}")

    print()


# ---------------------------------------------------------------------------
# Automated scoring
# ---------------------------------------------------------------------------


def annotator_kind(record: dict) -> str:
    """The kind of annotator behind a record's label.

    The corpus holds labels from more than one kind of annotator -- a
    human read, a machine-drafted label -- and the two are not the same
    evidence. The annotator field names the annotator ("human",
    "human:les", "synthetic:claude"); the kind is the part before the
    colon, because the name after it says who, not how.

    Args:
        record: One corpus sample.

    Returns:
        The kind of annotator, or ``"unattributed"`` for a record that
        names none.
    """
    raw = str(record.get("annotator") or "").strip()
    if not raw:
        return "unattributed"
    return raw.split(":", 1)[0].strip() or "unattributed"


def run_automated_scoring(samples: list[dict]) -> None:
    """Run automated scoring on all samples and compare to their labels.

    Uses ContentQualityScorer from mahavishnu.ingesters.quality_scorer —
    the same scorer the ingestion path runs, so the harness measures what
    the product measures. Accuracy is not measured: nothing produces it.

    The agreement is reported per kind of annotator, because a figure
    that blends a human read with a machine-drafted label is a figure
    about neither.

    Args:
        samples: Validated sample list.
    """
    try:
        from mahavishnu.ingesters.quality_scorer import ContentQualityScorer
    except ImportError as exc:
        print(f"  Automated Scoring: unavailable — {exc}")
        print("  The scorer could not be imported, so nothing was scored.")
        print()
        return

    scorer = ContentQualityScorer()
    measured = [dim for dim in DIMENSIONS if DIMENSION_METRIC[dim] is not None]
    unmeasured = [dim for dim in DIMENSIONS if DIMENSION_METRIC[dim] is None]

    print("  Automated Scoring (ContentQualityScorer):")
    print(f"  Measured: {', '.join(measured)}")
    if unmeasured:
        print(
            "  Accuracy is not measured: no scorer produces it. The aggregate "
            "label uses the scorer's overall weights (readability, depth, "
            "completeness); relevance is reported but not weighted."
        )
    print("  " + "-" * 78)
    header = (
        f"  {'ID':<26} "
        + " ".join(f"{d[:3].upper():>4}" for d in DIMENSIONS)
        + f"  {'Pred':<10} {'Label':<10} {'annotator':<12}"
    )
    print(header)
    print("  " + "-" * len(header.lstrip()))

    agreements: dict[str, list[int]] = {}

    for sample in samples:
        sid = sample.get("id", "?")[:24]

        auto_scores = automated_scores(sample, scorer)
        pred_label = predicted_label(auto_scores)

        label = sample.get("label", "?")
        kind = annotator_kind(sample)
        counted = agreements.setdefault(kind, [0, 0])
        if pred_label == label:
            counted[0] += 1
        counted[1] += 1

        dim_str = " ".join(
            f"{value:>4}" if value is not None else f"{'-':>4}"
            for value in (auto_scores[dim] for dim in DIMENSIONS)
        )
        match = "✓" if pred_label == label else "✗"
        print(f"  {sid:<26} {dim_str}  {pred_label:<10} {label:<10} {kind:<12} {match}")

    print()
    print("  Agreement with the label, by the kind of annotator behind it:")
    print()
    for kind in sorted(agreements):
        hits, total = agreements[kind]
        share = f"{100 * hits / total:.0f}%" if total else "0%"
        print(f"  {kind} (n={total}): {hits}/{total} ({share})")
    hits = sum(counted[0] for counted in agreements.values())
    total = sum(counted[1] for counted in agreements.values())
    kinds = ", ".join(sorted(agreements))
    share = f"{100 * hits / total:.0f}%" if total else "0%"
    print(
        f"  every label together (n={total}, mixed: {kinds}): {hits}/{total} ({share})"
    )
    print()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments.

    Args:
        argv: The arguments to parse. ``None`` reads the process's own.

    Returns:
        The parsed arguments.
    """
    parser = argparse.ArgumentParser(
        description="Evaluate content quality scores against a labeled JSONL dataset.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
Examples:
  %(prog)s
  %(prog)s data/ml/content-quality-samples.jsonl
  %(prog)s data/ml/content-quality-samples.jsonl --no-auto
  %(prog)s data/ml/content-quality-samples.jsonl --validate-only
        """,
    )
    parser.add_argument(
        "jsonl_path",
        type=Path,
        nargs="?",
        default=DEFAULT_CORPUS,
        help=(
            "Path to the JSONL file containing labeled content quality "
            "samples (default: the corpus this repository ships with)."
        ),
    )
    parser.add_argument(
        "--no-auto",
        action="store_true",
        help="Skip automated scoring (human-label summary only).",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Only validate schema, do not print statistics or scoring.",
    )
    return parser.parse_args(argv)


def main() -> None:
    """Main entry point."""
    args = parse_args()

    # Load samples
    samples = load_samples(args.jsonl_path)
    print(f"Loaded {len(samples)} samples from {args.jsonl_path}")

    # Validate schema
    all_issues: list[str] = []
    for i, sample in enumerate(samples, start=1):
        issues = validate_sample(sample, i)
        all_issues.extend(issues)

    if all_issues:
        print(f"\nValidation issues ({len(all_issues)}):")
        for issue in all_issues:
            print(issue, file=sys.stderr)
    else:
        print("All samples pass schema validation.")

    # Dataset checks — the two the dataset spec names the harness for.
    mismatches = flag_label_mismatches(samples)
    unjustified = flag_missing_justification(samples)
    if mismatches or unjustified:
        print("\nDataset checks:")
        for sample_id in mismatches:
            print(f"  label does not match its dimension scores: {sample_id}")
        for sample_id in unjustified:
            print(f"  all-5s scores without a justification: {sample_id}")
    else:
        print("\nDataset checks: no issues.")

    if args.validate_only:
        return

    # Compute and print statistics
    stats = compute_statistics(samples)
    print_report(samples, stats)

    # Run automated scoring
    if not args.no_auto:
        run_automated_scoring(samples)


if __name__ == "__main__":
    main()
