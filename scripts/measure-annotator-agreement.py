#!/usr/bin/env python3.14
"""Measure agreement between the corpus's labels and a second annotator.

The dataset spec asks for Cohen's kappa per dimension, target 0.6 or
above, with at least two annotators on a portion of the samples. This
is the tool that reports it: it reads the corpus and a file of second
annotations, and puts the two sets side by side.

It also reports the correlation between the shipped scorer's metric and
the corpus's label, per annotator kind, so the kappa and the
metric-vs-label figure are read from the same place instead of two.

It writes nothing. It is the tool that re-derives the figures quoted in
``data/ml/CORPUS_STATE.md``, so an agreement claim can be checked
rather than taken on trust.

Usage:
    python scripts/measure-annotator-agreement.py [corpus.jsonl] [second-labels.jsonl]
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import json
import math
from pathlib import Path
import sys
from typing import Any

from mahavishnu.ingesters.quality_scorer import (
    score_completeness,
    score_readability,
    score_relevance,
    score_technical_depth,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_CORPUS = REPO_ROOT / "data" / "ml" / "content-quality-samples.jsonl"
DEFAULT_SECOND = REPO_ROOT / "data" / "ml" / "content-quality-verification-labels.jsonl"

#: The rubric's dimensions, in the rubric's order.
DIMENSIONS = ("readability", "depth", "completeness", "accuracy", "relevance")

#: The scale each dimension is scored on.
SCALE = range(1, 6)

#: The rubric's dimensions the shipped scorer produces, and the function
#: for each. ``depth`` is the rubric's name for the scorer's
#: ``technical_depth``; ``accuracy`` has no scorer and is measured only
#: by agreement.
METRIC_SCORERS: dict[str, Callable[[str], float]] = {
    "readability": score_readability,
    "depth": score_technical_depth,
    "completeness": score_completeness,
    "relevance": score_relevance,
}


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
            a_score = a.get("scores", {}).get(dimension)
            b_score = b.get("scores", {}).get(dimension)
            if a_score is None or b_score is None:
                continue
            pairs[dimension].append((int(a_score), int(b_score)))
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
                    a_score = a.get("scores", {}).get(dimension)
                    b_score = b.get("scores", {}).get(dimension)
                    if a_score is None or b_score is None:
                        continue
                    pairs[dimension].append((int(a_score), int(b_score)))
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
        a_label = _aggregate_label_or_none(a)
        b_label = _aggregate_label_or_none(b)
        if a_label is None or b_label is None:
            continue
        pairs.append((a_label, b_label))
    return pairs


def _aggregate_label_or_none(record: dict[str, Any]) -> str | None:
    """The record's aggregate label, or None when its scores are partial.

    A record labelled on fewer than the five dimensions has no aggregate
    label, and is skipped rather than scored on a guess.
    """
    label = record.get("label")
    if label:
        return str(label)
    scores = record.get("scores") or {}
    if any(dimension not in scores for dimension in DIMENSIONS):
        return None
    return aggregate_label(scores)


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
        if not scores:
            continue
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


def annotator_kind(record: dict[str, Any]) -> str:
    """The kind of annotator behind a record's label.

    The annotator field names the annotator ("human", "human:les",
    "synthetic:claude"); the kind is the part before the colon, because
    the name after it says who, not how.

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
    records: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """The records, grouped by the kind of annotator behind their labels.

    Args:
        records: The records to group.

    Returns:
        Each kind of annotator, with the records it labelled.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        groups.setdefault(annotator_kind(record), []).append(record)
    return groups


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


def pearson_ci(xs: list[float], ys: list[float]) -> tuple[float, float]:
    """The 95% confidence interval for Pearson correlation, via Fisher z.

    Returns ``(0.0, 0.0)`` when there are fewer than four points or
    either series has no spread, because no interval can be computed.
    """
    n = len(xs)
    if n < 4 or len(set(xs)) < 2 or len(set(ys)) < 2:
        return (0.0, 0.0)
    r = max(min(pearson(xs, ys), 0.999999), -0.999999)
    z = math.atanh(r)
    spread = 1.959963984540054 / math.sqrt(n - 3)
    return (math.tanh(z - spread), math.tanh(z + spread))


def _correlation_rows(
    group: list[dict[str, Any]],
    scorers: Mapping[str, Callable[[str], float]],
    texts: Mapping[str, str] | None = None,
) -> list[tuple[str, float, int, float, float]]:
    """One (dimension, correlation, n, ci_low, ci_high) row per dimension."""
    rows: list[tuple[str, float, int, float, float]] = []
    for dimension, function in scorers.items():
        xs: list[float] = []
        ys: list[float] = []
        for record in group:
            label = (record.get("scores") or {}).get(dimension)
            if label is None:
                continue
            if texts is None:
                text = str(record.get("content", ""))
            else:
                text = texts.get(str(record.get("id")), "")
            xs.append(float(function(text)))
            ys.append(float(label))
        low, high = pearson_ci(xs, ys)
        rows.append((dimension, pearson(xs, ys), len(xs), low, high))
    return rows


def correlation_by_kind(
    records: list[dict[str, Any]],
    scorers: Mapping[str, Callable[[str], float]] | None = None,
) -> dict[str, list[tuple[str, float, int, float, float]]]:
    """The scorer's metric against the label, per annotator kind.

    A correlation measured across two kinds of annotator is a number
    about neither, so each kind is correlated with its own labels.
    A record whose label for a dimension is missing contributes to
    neither series for that dimension.

    Args:
        records: The corpus records.
        scorers: Each dimension name, with the function that scores it.
            Defaults to the shipped scorer's functions.

    Returns:
        Each kind of annotator, with one (dimension, correlation, n,
        95% CI low, 95% CI high) row per dimension the scorer produces.
    """
    if scorers is None:
        scorers = METRIC_SCORERS
    return {
        kind: _correlation_rows(group, scorers)
        for kind, group in sorted(group_by_annotator_kind(records).items())
    }


def correlation_by_annotator(
    records: list[dict[str, Any]],
    corpus: list[dict[str, Any]],
    scorers: Mapping[str, Callable[[str], float]] | None = None,
) -> dict[str, list[tuple[str, float, int, float, float]]]:
    """The scorer's metric against each second annotator's labels.

    A second annotator's file carries labels, not the document text, so
    the text to score is looked up by record id in the corpus.

    Args:
        records: The second annotator's records.
        corpus: The corpus records that carry the document content.
        scorers: Each dimension name, with the function that scores it.
            Defaults to the shipped scorer's functions.

    Returns:
        Each annotator, with its dimension rows.
    """
    if scorers is None:
        scorers = METRIC_SCORERS
    texts = {str(record.get("id")): str(record.get("content", "")) for record in corpus}
    return {
        annotator: _correlation_rows(group, scorers, texts)
        for annotator, group in sorted(group_by_annotator(records).items())
    }


def print_correlation_table(
    rows_by_kind: dict[str, list[tuple[str, float, int, float, float]]], heading: str
) -> None:
    """Print the metric-vs-label correlation for each annotator group.

    Args:
        rows_by_kind: Each annotator group, with its dimension rows.
        heading: What this table's correlations are.
    """
    print(heading)
    for kind, rows in rows_by_kind.items():
        print(f"{kind}:")
        print(f"  {'dimension':<16}{'correlation':>13}{'95% CI':>22}{'n':>5}")
        for dimension, correlation, count, low, high in rows:
            interval = f"[{low:.3f}, {high:.3f}]" if count >= 4 else "n/a"
            print(f"  {dimension:<16}{correlation:>13.3f}{interval:>22}{count:>5}")
    print()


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

    print_correlation_table(
        correlation_by_kind(corpus),
        "The shipped scorer's metric against the corpus's labels, by annotator kind",
    )
    print_correlation_table(
        correlation_by_annotator(second, corpus),
        "The shipped scorer's metric against the second annotators' labels",
    )
    print(
        "A kappa on a handful of documents is a direction, not a "
        "calibration. A kappa of 0 beside high exact agreement means "
        "the first rater never varied."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
