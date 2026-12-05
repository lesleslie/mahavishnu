#!/usr/bin/env python3
"""Promote labelled candidates into the content-quality corpus.

The harvester gathers candidates and the annotator labels them; this
moves the labelled ones into the corpus.

The corpus holds **labelled** samples only, so a candidate nobody
labelled stays out of it. A candidate whose aggregate label disagrees
with the mean of its own dimension scores is refused rather than
quietly written down — that disagreement is the shape of a labelling
slip, and the corpus has none.

Usage:
    python scripts/promote-quality-candidates.py \\
        --labels data/ml/quality-labels.csv --annotator "human:les"
"""

from __future__ import annotations

import argparse
import csv
from datetime import UTC, datetime
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_CANDIDATES = REPO_ROOT / "data" / "ml" / "content-quality-candidates.jsonl"
DEFAULT_CORPUS = REPO_ROOT / "data" / "ml" / "content-quality-samples.jsonl"
DEFAULT_LABELS = REPO_ROOT / "data" / "ml" / "quality-labels-template.csv"

#: The rubric's dimensions.
DIMENSIONS = ("readability", "depth", "completeness", "accuracy", "relevance")

#: The aggregate label a mean of dimension scores implies.
LABEL_THRESHOLDS = {"good": 4.0, "acceptable": 3.0, "poor": 0.0}


def label_for_mean(mean: float) -> str:
    """The aggregate label a mean of dimension scores implies.

    Args:
        mean: The mean of the 1-5 dimension scores.

    Returns:
        ``"good"``, ``"acceptable"`` or ``"poor"``.
    """
    if mean >= LABEL_THRESHOLDS["good"]:
        return "good"
    if mean >= LABEL_THRESHOLDS["acceptable"]:
        return "acceptable"
    return "poor"


def read_jsonl(path: Path) -> list[dict]:
    """Read a JSONL file.

    Args:
        path: The file to read.

    Returns:
        Its records.
    """
    records: list[dict] = []
    if not path.exists():
        return records
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        records.append(json.loads(stripped))
    return records


def read_labels(path: Path) -> dict[str, dict]:
    """Read the annotator's label rows.

    Args:
        path: The CSV the annotator filled in.

    Returns:
        The rows, keyed by candidate id.
    """
    rows: dict[str, dict] = {}
    if not path.exists():
        return rows
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            candidate_id = (row.get("id") or "").strip()
            if candidate_id:
                rows[candidate_id] = row
    return rows


def parse_scores(row: dict) -> tuple[dict[str, int] | None, str]:
    """The dimension scores of a label row.

    Args:
        row: One row of the annotator's CSV.

    Returns:
        The scores, and the reason there are none.
    """
    scores: dict[str, int] = {}
    for dimension in DIMENSIONS:
        raw = (row.get(dimension) or "").strip()
        if not raw:
            return (None, f"{dimension} is not filled in")
        try:
            score = int(raw)
        except ValueError:
            return (None, f"{dimension} is not a number: {raw!r}")
        if not 1 <= score <= 5:
            return (None, f"{dimension} is outside the 1-5 scale: {raw!r}")
        scores[dimension] = score
    return (scores, "")


def promote(
    candidates: list[dict],
    labels: dict[str, dict],
    corpus: list[dict],
    annotator: str,
    now: str,
) -> tuple[list[dict], list[tuple[str, str]]]:
    """The records to add to the corpus, and the rows that were refused.

    Args:
        candidates: The harvested candidate records.
        labels: The annotator's label rows, keyed by candidate id.
        corpus: The records already in the corpus.
        annotator: Who labelled them.
        now: The ISO timestamp to record.

    Returns:
        The records to add, and the refused rows with their reasons.
    """
    promoted: list[dict] = []
    refused: list[tuple[str, str]] = []
    known = {candidate["id"]: candidate for candidate in candidates}
    in_corpus = {record.get("id") for record in corpus}
    #: The documents the corpus already holds, whatever id they carry.
    #: The corpus's existing samples carry ULID ids and the harvested
    #: candidates carry ``source-{hash}`` ids, so the two namespaces
    #: never match -- but the document is the same thing either way.
    in_corpus_sources = {
        (record.get("source") or "").strip().rstrip("/") for record in corpus
    }

    for candidate_id, row in labels.items():
        label = (row.get("label") or "").strip()
        notes = (row.get("notes") or "").strip()
        filled = [(row.get(dimension) or "").strip() for dimension in DIMENSIONS]
        if not label and not any(filled):
            # Nobody labelled it — not done, not a mistake.
            continue

        if candidate_id not in known:
            refused.append((candidate_id, "no candidate carries that id"))
            continue
        if candidate_id in in_corpus:
            refused.append((candidate_id, "already in the corpus"))
            continue
        source = (known[candidate_id].get("source") or "").strip().rstrip("/")
        if source and source in in_corpus_sources:
            refused.append((candidate_id, "the corpus already holds this document"))
            continue

        scores, reason = parse_scores(row)
        if scores is None:
            refused.append((candidate_id, reason))
            continue
        if label not in LABEL_THRESHOLDS:
            refused.append(
                (
                    candidate_id,
                    f"label is not one of {sorted(LABEL_THRESHOLDS)}: {label!r}",
                )
            )
            continue
        if not notes:
            refused.append(
                (candidate_id, "notes are empty — a human label needs a reason")
            )
            continue

        mean = sum(scores.values()) / len(scores)
        if label_for_mean(mean) != label:
            refused.append(
                (
                    candidate_id,
                    f"the label {label!r} disagrees with the scores' mean of {mean:.2f}",
                )
            )
            continue

        record = dict(known[candidate_id])
        record["scores"] = scores
        record["label"] = label
        record["notes"] = notes
        record["annotator"] = annotator
        record["annotated_at"] = now
        promoted.append(record)

    return promoted, refused


def main() -> None:
    """Promote the labelled candidates into the corpus."""
    args = parse_args()

    candidates = read_jsonl(args.candidates)
    corpus = read_jsonl(args.corpus)
    labels = read_labels(args.labels)

    now = datetime.now(UTC).isoformat()
    promoted, refused = promote(
        candidates, labels, corpus, annotator=args.annotator, now=now
    )

    if promoted:
        with args.corpus.open("a", encoding="utf-8") as handle:
            for record in promoted:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(f"Promoted {len(promoted)} candidates into {args.corpus}")
    else:
        print("No candidates were promoted.")

    if refused:
        print(f"\nRefused {len(refused)} rows:")
        for candidate_id, reason in refused:
            print(f"  {candidate_id} — {reason}")
        raise SystemExit(1)

    print(f"The corpus now holds {len(corpus) + len(promoted)} samples.")


def parse_args() -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(
        description="Promote labelled candidates into the content-quality corpus.",
    )
    parser.add_argument(
        "--candidates",
        type=Path,
        default=DEFAULT_CANDIDATES,
        help="The harvested candidates (default: data/ml/content-quality-candidates.jsonl).",
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=DEFAULT_CORPUS,
        help="The corpus to add to (default: data/ml/content-quality-samples.jsonl).",
    )
    parser.add_argument(
        "--labels",
        type=Path,
        default=DEFAULT_LABELS,
        help="The annotator's filled CSV (default: data/ml/quality-labels-template.csv).",
    )
    parser.add_argument(
        "--annotator",
        default="human",
        help="Who labelled the samples (default: human).",
    )
    return parser.parse_args()


if __name__ == "__main__":
    main()
