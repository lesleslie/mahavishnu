#!/usr/bin/env python3.14
"""Measure agreement between the corpus's labels and a second annotator.

The dataset spec asks for Cohen's kappa per dimension, target 0.6 or
above, with at least two annotators on a portion of the samples. This
is the tool that reports it: it reads the corpus and a file of second
annotations, and puts the two sets side by side.

It writes nothing. It is the tool that re-derives the figures quoted in
``data/ml/CORPUS_STATE.md``, so an agreement claim can be checked
rather than taken on trust.

Usage:
    python scripts/measure-annotator-agreement.py [corpus.jsonl] [second-labels.jsonl]
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_CORPUS = REPO_ROOT / "data" / "ml" / "content-quality-samples.jsonl"
DEFAULT_SECOND = REPO_ROOT / "data" / "ml" / "content-quality-verification-labels.jsonl"

#: The rubric's dimensions, in the rubric's order.
DIMENSIONS = ("readability", "depth", "completeness", "accuracy", "relevance")

#: The scale each dimension is scored on.
SCALE = range(1, 6)


def load_records(path: Path) -> list[dict[str, Any]]:
    """Load a JSONL file of records.

    Args:
        path: The file to read.

    Returns:
        Its records.
    """
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").split("\n"):
        if not line.strip():
            continue
        parsed = json.loads(line)
        if isinstance(parsed, dict):
            records.append(parsed)
    return records


def label_for_mean(mean: float) -> str:
    """The aggregate label a mean of dimension scores implies.

    Args:
        mean: The mean of the 1-5 dimension scores.

    Returns:
        ``"good"``, ``"acceptable"`` or ``"poor"``.
    """
    if mean >= 4.0:
        return "good"
    if mean >= 3.0:
        return "acceptable"
    return "poor"


def aggregate_label(scores: dict[str, Any]) -> str:
    """The aggregate label of a record's five dimension scores.

    Args:
        scores: The record's ``scores`` object.

    Returns:
        ``"good"``, ``"acceptable"`` or ``"poor"``.
    """
    values = [scores[dimension] for dimension in DIMENSIONS]
    return label_for_mean(sum(values) / len(values))


def cohen_kappa(pairs: list[tuple[int, int]]) -> float:
    """Cohen's kappa for two raters over the 1-5 scale.

    A rater who gave every item the same score has no variance to
    correlate, and kappa is 0 however the other rater spread -- the
    formula divides by a zero spread. So the exact agreement is
    reported alongside it, and a kappa of 0 beside high agreement
    means the first rater did not vary.

    Args:
        pairs: The two raters' scores, item by item.

    Returns:
        The kappa, or 0.0 when it cannot be computed.
    """
    n = len(pairs)
    if n < 2:
        return 0.0
    observed = sum(1 for a, b in pairs if a == b) / n
    expected = sum(
        (sum(1 for a, _ in pairs if a == c) / n)
        * (sum(1 for _, b in pairs if b == c) / n)
        for c in SCALE
    )
    if expected >= 1.0:
        return 0.0
    return (observed - expected) / (1 - expected)


def shared(
    first: list[dict[str, Any]], second: list[dict[str, Any]]
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """The records both sets carry, paired by id.

    Args:
        first: The first annotator's records.
        second: The second annotator's records.

    Returns:
        One (first, second) pair per shared document.
    """
    by_id = {record["id"]: record for record in second}
    return [(record, by_id[record["id"]]) for record in first if record["id"] in by_id]


def dimension_pairs(
    first: list[dict[str, Any]], second: list[dict[str, Any]]
) -> dict[str, list[tuple[int, int]]]:
    """The two raters' scores, per dimension, for every shared document.

    Args:
        first: The first annotator's records.
        second: The second annotator's records.

    Returns:
        Each dimension, with one (first, second) score pair per document.
    """
    pairs: dict[str, list[tuple[int, int]]] = {d: [] for d in DIMENSIONS}
    for a, b in shared(first, second):
        for dimension in DIMENSIONS:
            pairs[dimension].append(
                (int(a["scores"][dimension]), int(b["scores"][dimension]))
            )
    return pairs


def pairwise_dimension_pairs(
    groups: list[list[dict[str, Any]]],
) -> dict[str, list[tuple[int, int]]]:
    """Every pair of documents labelled by two different annotators.

    Args:
        groups: One list of records per annotator.

    Returns:
        Each dimension, with one score pair per pair of annotators.
    """
    pairs: dict[str, list[tuple[int, int]]] = {d: [] for d in DIMENSIONS}
    for index, first in enumerate(groups):
        for second in groups[index + 1 :]:
            for a, b in shared(first, second):
                for dimension in DIMENSIONS:
                    pairs[dimension].append(
                        (int(a["scores"][dimension]), int(b["scores"][dimension]))
                    )
    return pairs


def label_pairs(
    first: list[dict[str, Any]], second: list[dict[str, Any]]
) -> list[tuple[str, str]]:
    """The two raters' aggregate labels for every shared document.

    Args:
        first: The first annotator's records.
        second: The second annotator's records.

    Returns:
        One (first, second) label pair per shared document.
    """
    pairs: list[tuple[str, str]] = []
    for a, b in shared(first, second):
        pairs.append(
            (
                a.get("label") or aggregate_label(a.get("scores", {})),
                b.get("label") or aggregate_label(b.get("scores", {})),
            )
        )
    return pairs


def print_agreement_table(
    pairs: dict[str, list[tuple[int, int]]], heading: str
) -> None:
    """Print the per-dimension agreement between two sets of labels.

    Args:
        pairs: Each dimension, with one score pair per document.
        heading: What this table's labels are.
    """
    print(heading)
    print(f"{'dimension':<16}{'exact':>12}{'within 1':>12}{'kappa':>9}")
    print("-" * 49)
    for dimension in DIMENSIONS:
        scores = pairs[dimension]
        exact = sum(1 for a, b in scores if a == b)
        near = sum(1 for a, b in scores if abs(a - b) <= 1)
        print(
            f"{dimension:<16}"
            f"{f'{exact}/{len(scores)}':>12}"
            f"{f'{near}/{len(scores)}':>12}"
            f"{cohen_kappa(scores):>9.3f}"
        )
    print()


def group_by_annotator(
    records: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """The records, grouped by the annotator behind them.

    Args:
        records: The records to group.

    Returns:
        Each annotator, with the records it labelled.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        groups.setdefault(str(record.get("annotator", "")), []).append(record)
    return groups


def main(argv: list[str]) -> int:
    """Report the agreement between the corpus's labels and a second annotator."""
    corpus_path = Path(argv[1]) if len(argv) > 1 else DEFAULT_CORPUS
    second_path = Path(argv[2]) if len(argv) > 2 else DEFAULT_SECOND
    for path in (corpus_path, second_path):
        if not path.is_file():
            print(f"not found: {path}", file=sys.stderr)
            return 1

    corpus = load_records(corpus_path)
    second = load_records(second_path)
    if not corpus or not second:
        print("nothing to compare", file=sys.stderr)
        return 1

    groups = group_by_annotator(second)
    print(f"corpus:  {corpus_path}")
    print(f"second:  {second_path}")
    for annotator, records in sorted(groups.items()):
        print(f"  {annotator}: {len(records)} records")
    compared = sum(len(shared(corpus, group)) for group in groups.values())
    print(f"labels compared: {compared}")
    print()

    # Each annotator's records are compared with the corpus's
    # separately: the second file holds one record per annotator per
    # document, so pairing by id alone would keep only the last.
    against_corpus: dict[str, list[tuple[int, int]]] = {d: [] for d in DIMENSIONS}
    labels_against_corpus: list[tuple[str, str]] = []
    for group in groups.values():
        for dimension, pairs in dimension_pairs(corpus, group).items():
            against_corpus[dimension].extend(pairs)
        labels_against_corpus.extend(label_pairs(corpus, group))

    print_agreement_table(
        against_corpus,
        "The corpus's labels against the second annotators",
    )
    if len(groups) > 1:
        print_agreement_table(
            pairwise_dimension_pairs(list(groups.values())),
            "The second annotators against each other",
        )

    if labels_against_corpus:
        same = sum(1 for a, b in labels_against_corpus if a == b)
        print(
            f"aggregate label: {same}/{len(labels_against_corpus)} "
            f"({100 * same / len(labels_against_corpus):.0f}%)"
        )
    print()
    print(
        "A kappa on a handful of documents is a direction, not a "
        "calibration. A kappa of 0 beside high exact agreement means "
        "the first rater never varied."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
