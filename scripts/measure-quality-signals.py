#!/usr/bin/env python3.14
"""Measure the content quality scorer's metrics against the labelled corpus.

The rubric's dimensions are human-scored on 1-5. The scorer produces
0.0-1.0. This tool puts the two on one table: it scores every sample,
converts to the rubric's scale the way ``scripts/eval-content-quality.py``
does, and reports the correlation between the scorer's number and the
label for each dimension. It also reports the raw 0.0-1.0 correlation,
because rounding to 1-5 buckets discards the ordering the metric carries.

The corpus holds labels from more than one kind of annotator, and a
correlation measured across two kinds is a number about neither. So the
report is split: each kind of annotator gets its own figure, and the
figure over every label together is marked as the mixed one it is.

It is a diagnostic. It writes nothing, and it is the tool that re-derives
the figures quoted in the relevance plan, so a calibration claim can be
checked rather than taken on trust.

Usage:
    python scripts/measure-quality-signals.py [corpus.jsonl]
"""

from __future__ import annotations

from collections.abc import Mapping
import json
import math
from pathlib import Path
import sys
from typing import Any

from mahavishnu.ingesters.quality_scorer import (
    ContentQualityScorer,
    score_completeness,
    score_readability,
    score_relevance,
    score_technical_depth,
)

#: The repository this script lives in. The corpus it reads by default
#: is resolved from here rather than from the working directory, so the
#: documented command measures this repository's corpus whichever
#: directory it is run from -- and never another checkout's.
REPO_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_CORPUS = REPO_ROOT / "data" / "ml" / "content-quality-samples.jsonl"

#: The rubric's dimensions and the scorer function that produces each.
#: ``technical_depth`` is the scorer's name for the rubric's "depth".
DIMENSIONS: dict[str, Any] = {
    "readability": score_readability,
    "depth": score_technical_depth,
    "completeness": score_completeness,
    "relevance": score_relevance,
}


def load_samples(path: Path) -> tuple[list[dict[str, Any]], list[int]]:
    """Load the corpus, reporting every line that could not be parsed.

    Args:
        path: The JSONL corpus.

    Returns:
        The parsed samples and the line numbers that were skipped.
    """
    samples: list[dict[str, Any]] = []
    skipped: list[int] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
        if not line.strip():
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            skipped.append(number)
            continue
        if isinstance(parsed, dict):
            samples.append(parsed)
        else:
            skipped.append(number)
    return samples, skipped


def annotator_kind(record: dict[str, Any]) -> str:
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


def group_by_annotator_kind(
    samples: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """The samples, grouped by the kind of annotator behind their labels.

    Args:
        samples: The corpus samples.

    Returns:
        Each kind of annotator, with the samples it labelled.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for sample in samples:
        groups.setdefault(annotator_kind(sample), []).append(sample)
    return groups


def to_five(value: float) -> int:
    """Convert a 0.0-1.0 score to the rubric's 1-5 scale."""
    return round(value * 5)


def score_raw_samples(samples: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    """The scorer's raw 0.0-1.0 value for every dimension of every sample.

    Args:
        samples: The corpus samples.

    Returns:
        Each sample's id, with its dimension's raw fractional score.
    """
    return {
        str(sample.get("id")): {
            name: float(function(sample.get("content", "")))
            for name, function in DIMENSIONS.items()
        }
        for sample in samples
    }


def bucket_scores(
    raw_scores: Mapping[str, Mapping[str, float]],
) -> dict[str, dict[str, int]]:
    """Convert raw scores to the rubric's 1-5 scale the evaluation uses."""
    return {
        sample_id: {name: to_five(value) for name, value in values.items()}
        for sample_id, values in raw_scores.items()
    }


def score_samples(samples: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """The scorer's value for every dimension of every sample.

    Keyed by the sample's id, so one pass over the scorer serves every
    group the report is split into.

    Args:
        samples: The corpus samples.

    Returns:
        Each sample's id, with its dimension values on the 1-5 scale.
    """
    return bucket_scores(score_raw_samples(samples))


def collect_series(
    samples: list[dict[str, Any]],
    scores: Mapping[str, Mapping[str, float | int]] | None = None,
) -> tuple[dict[str, list[float]], dict[str, list[float]]]:
    """The scorer's values and the label values, per dimension.

    A sample whose label for a dimension is missing contributes to
    neither series for that dimension: it is unmeasured rather than
    badly measured, and Pearson pairs its inputs, so the two series
    have to be the same length.

    Args:
        samples: The samples to measure.
        scores: The scorer's values keyed by sample id, as returned by
            :func:`score_samples`. Computed from the samples when
            absent.

    Returns:
        The scorer's values and the label values, per dimension.
    """
    if scores is None:
        scores = score_raw_samples(samples)
    auto: dict[str, list[float]] = {name: [] for name in DIMENSIONS}
    human: dict[str, list[float]] = {name: [] for name in DIMENSIONS}
    for sample in samples:
        labels = sample.get("scores") or {}
        values = scores.get(str(sample.get("id")), {})
        for name in DIMENSIONS:
            label = labels.get(name)
            if label is None or name not in values:
                continue
            auto[name].append(float(values[name]))
            human[name].append(float(label))
    return auto, human


def pearson(xs: list[float], ys: list[float]) -> float:
    """Pearson correlation, or 0.0 when either series has no spread."""
    n = len(xs)
    if n < 2:
        return 0.0
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    numerator = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True))
    spread_x = math.sqrt(sum((x - mean_x) ** 2 for x in xs))
    spread_y = math.sqrt(sum((y - mean_y) ** 2 for y in ys))
    if not spread_x or not spread_y:
        return 0.0
    return numerator / (spread_x * spread_y)


def correlation_rows(
    auto: dict[str, list[float]],
    human: dict[str, list[float]],
) -> list[tuple[str, float, int, float, float]]:
    """Per dimension: name, correlation, distinct values, minimum, maximum.

    Args:
        auto: The scorer's values, per dimension.
        human: The label values, per dimension.

    Returns:
        One row per dimension.
    """
    rows: list[tuple[str, float, int, float, float]] = []
    for name in DIMENSIONS:
        values = auto[name]
        if not values:
            rows.append((name, 0.0, 0, 0.0, 0.0))
            continue
        rows.append(
            (
                name,
                pearson(values, human[name]),
                len(set(values)),
                min(values),
                max(values),
            )
        )
    return rows


def print_dimension_table(
    auto: dict[str, list[float]],
    human: dict[str, list[float]],
    heading: str,
) -> None:
    """Print one dimension's correlations, under a heading.

    Args:
        auto: The scorer's values, per dimension.
        human: The label values, per dimension.
        heading: What this table's labels are.
    """
    print(heading)
    print(f"{'dimension':<16}{'correlation':>13}{'distinct':>10}{'min':>8}{'max':>8}")
    print("-" * 55)
    for name, correlation, distinct, low, high in correlation_rows(auto, human):
        print(f"{name:<16}{correlation:>13.3f}{distinct:>10}{low:>8.3f}{high:>8.3f}")
    print()


def main(argv: list[str]) -> int:
    """Score the corpus and report the correlation per dimension."""
    path = Path(argv[1]) if len(argv) > 1 else DEFAULT_CORPUS
    if not path.is_file():
        print(f"corpus not found: {path}", file=sys.stderr)
        return 1

    samples, skipped = load_samples(path)

    print(f"corpus: {path}")
    print(f"samples loaded: {len(samples)}")
    print(f"lines skipped: {len(skipped)}" + (f" ({skipped})" if skipped else ""))
    if not samples:
        print("no usable samples", file=sys.stderr)
        return 1

    scorer = ContentQualityScorer()

    print()
    print(
        f"{'ID':<26}"
        + "".join(f"{name[:4]:>9}" for name in DIMENSIONS)
        + f"{'annotator':>13}"
    )
    print(f"{'':<26}" + "".join(f"{'auto/label':>9}" for _ in DIMENSIONS))
    print("-" * (26 + 9 * len(DIMENSIONS) + 13))

    for sample in samples:
        content = sample.get("content", "")
        report = scorer.score(content, content_id=str(sample.get("id", "?")))
        metrics = {metric.name: metric.score for metric in report.metrics}
        scores = sample.get("scores", {})
        cells = []
        for name, function in DIMENSIONS.items():
            value = to_five(float(function(content)))
            label = scores.get(name)
            cells.append(f"{value}/{label if label is not None else '-'}")
        print(
            f"{str(sample.get('id', '?'))[:24]:<26}"
            + "".join(f"{cell:>9}" for cell in cells)
            + f"{annotator_kind(sample):>13}"
        )

    raw_scored = score_raw_samples(samples)
    scored = bucket_scores(raw_scored)
    groups = group_by_annotator_kind(samples)

    print()
    print("Correlation with the label, by the kind of annotator behind it.")
    print()

    for kind, group in groups.items():
        auto, human = collect_series(group, scored)
        print_dimension_table(auto, human, f"{kind} (n={len(group)})")

    auto, human = collect_series(samples, scored)
    kinds = ", ".join(sorted(groups))
    print_dimension_table(
        auto, human, f"every label together (n={len(samples)}, mixed: {kinds})"
    )

    print("Raw 0.0-1.0 correlation with the label, by annotator kind.")
    print()
    for kind, group in groups.items():
        raw_auto, raw_labels = collect_series(group, raw_scored)
        print_dimension_table(raw_auto, raw_labels, f"{kind} (n={len(group)})")
    raw_auto, raw_labels = collect_series(samples, raw_scored)
    print_dimension_table(
        raw_auto,
        raw_labels,
        f"every label together (n={len(samples)}, mixed: {kinds})",
    )

    print(f"n = {len(samples)} samples.")
    print(
        "A correlation measured on a corpus this size is a direction, "
        "not a calibration."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
