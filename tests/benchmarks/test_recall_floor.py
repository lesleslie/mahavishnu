"""Repo-local recall floor gate (REQ-FLEETMEM-001).

The floor is read from ``mahavishnu/benchmarks/recall/baseline.json`` —
the measured baseline committed by
``python -m mahavishnu.benchmarks.recall.run --dataset all --publish``.
A surface whose committed result set is emptied fails: recall over zero
records raises rather than scoring zero.

Until a labelled dataset exists and a baseline has been published, the
baseline check has nothing to assert. It does not skip silently in that
case: it fails if a labelled dataset is present without a baseline.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mahavishnu.benchmarks.recall.datasets import discover_datasets
from mahavishnu.benchmarks.recall.scoring import recall_at_k

# req: REQ-FLEETMEM-001

RECALL_DIR = (
    Path(__file__).resolve().parents[2] / "mahavishnu" / "benchmarks" / "recall"
)
BASELINE_PATH = RECALL_DIR / "baseline.json"
RESULTS_DIR = RECALL_DIR / "results"


def _records_for(dataset: str, surface: str, run_id: str) -> list[dict[str, object]]:
    """Load the per-question records for one committed baseline run."""
    path = RESULTS_DIR / dataset / surface / f"{run_id}.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def test_empty_results_fail_the_floor() -> None:
    """A deliberately emptied result set fails instead of scoring zero."""
    with pytest.raises(ValueError, match="zero records"):
        recall_at_k([], 5)


def test_committed_baseline_floor_holds() -> None:
    """Every committed surface meets its recorded floor."""
    labelled = discover_datasets(RECALL_DIR / "datasets")
    if not BASELINE_PATH.exists():
        assert not labelled, (
            "labelled recall datasets exist but no baseline.json is committed — "
            "run python -m mahavishnu.benchmarks.recall.run --dataset all --publish"
        )
        pytest.skip("no recall baseline published yet (Phase 1 in progress)")

    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    checked = 0
    for dataset, rows in baseline.get("datasets", {}).items():
        for surface, row in rows.items():
            run_ids = row.get("run_ids", {})
            for k_text, floor in row["recall_at_k"].items():
                run_id = run_ids.get(k_text, row["run_id"])
                records = _records_for(dataset, surface, run_id)
                measured = recall_at_k(records, int(k_text))
                assert measured >= float(floor), (
                    f"{dataset}/{surface} R@{k_text} fell to {measured:.3f} "
                    f"below floor {floor:.3f}"
                )
                checked += 1
    assert checked > 0, "baseline.json has no surface entries"
