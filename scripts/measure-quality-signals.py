#!/usr/bin/env python3.14
"""Measure the content quality scorer's metrics against the labelled corpus.

The rubric's dimensions are human-scored on 1-5. The scorer produces
0.0-1.0. This tool puts the two on one table: it scores every sample,
converts to the rubric's scale the way ``scripts/eval-content-quality.py``
does, and reports the correlation between the scorer's number and the
human label for each dimension.

It is a diagnostic. It writes nothing, and it is the tool that re-derives
the figures quoted in the relevance plan, so a calibration claim can be
checked rather than taken on trust.

Usage:
    python scripts/measure-quality-signals.py [corpus.jsonl]
"""

from __future__ import annotations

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


def to_five(value: float) -> int:
    """Convert a 0.0-1.0 score to the rubric's 1-5 scale."""
    return round(value * 5)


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

    auto: dict[str, list[float]] = {name: [] for name in DIMENSIONS}
    human: dict[str, list[float]] = {name: [] for name in DIMENSIONS}

    print()
    print(f"{'ID':<26}" + "".join(f"{name[:4]:>9}" for name in DIMENSIONS))
    print(f"{'':<26}" + "".join(f"{'auto/hum':>9}" for _ in DIMENSIONS))
    print("-" * (26 + 9 * len(DIMENSIONS)))

    for sample in samples:
        content = sample.get("content", "")
        report = scorer.score(content, content_id=str(sample.get("id", "?")))
        metrics = {metric.name: metric.score for metric in report.metrics}
        scores = sample.get("scores", {})
        cells = []
        for name, function in DIMENSIONS.items():
            value = to_five(float(function(content)))
            label = scores.get(name)
            auto[name].append(float(value))
            human[name].append(float(label) if label is not None else 0.0)
            cells.append(f"{value}/{label if label is not None else '-'}")
        print(
            f"{str(sample.get('id', '?'))[:24]:<26}" + "".join(f"{c:>9}" for c in cells)
        )

    print()
    print(f"{'dimension':<16}{'correlation':>13}{'distinct':>10}{'min':>8}{'max':>8}")
    print("-" * 55)
    for name in DIMENSIONS:
        values = auto[name]
        print(
            f"{name:<16}{pearson(values, human[name]):>13.3f}"
            f"{len(set(values)):>10}{min(values):>8.3f}{max(values):>8.3f}"
        )

    print()
    print(f"n = {len(samples)} samples.")
    print(
        "A correlation measured on a corpus this size is a direction, "
        "not a calibration."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
