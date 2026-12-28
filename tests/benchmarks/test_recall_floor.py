"""Repo-local recall floor gate (REQ-FLEETMEM-001).

The floor is read from ``mahavishnu/benchmarks/recall/baseline.json`` —
the measured baseline committed by
``python -m mahavishnu.benchmarks.recall.run --dataset all --publish``.
A surface whose committed result set is emptied fails: recall over zero
records raises rather than scoring zero.

How the gate runs: it is a pytest test under ``tests/``, so
``crackerjack run -t`` collects it when Crackerjack runs the test suite
(``--full-tests`` when the data files changed, because the default
``--testmon`` selects by changed Python source). The fast merge gate
(``crackerjack run -v -f``) runs hooks compiled into the installed
Crackerjack package and has no repository-local hook slot in 0.97.3, so
it does not run this test; run
``pytest tests/benchmarks/test_recall_floor.py --no-cov`` directly when
a change touches the benchmark artefacts.

Until a labelled dataset exists and a baseline has been published, the
baseline check has nothing to assert. It does not skip silently in that
case: it fails if a labelled dataset is present without a baseline.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from mahavishnu.benchmarks.recall.datasets import discover_datasets
from mahavishnu.benchmarks.recall.scoring import recall_at_k

# req: REQ-FLEETMEM-001

RECALL_DIR = (
    Path(__file__).resolve().parents[2] / "mahavishnu" / "benchmarks" / "recall"
)
BASELINE_PATH = RECALL_DIR / "baseline.json"
RESULTS_DIR = RECALL_DIR / "results"


def _records_for(
    recall_dir: Path, dataset: str, surface: str, run_id: str
) -> list[dict[str, object]]:
    """Load the per-question records for one committed baseline run."""
    path = recall_dir / "results" / dataset / surface / f"{run_id}.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _floor_violations(recall_dir: Path) -> list[str]:
    """Return one message per surface/cutoff that violates its floor.

    An unreadable or empty result set is a violation, not a skip: the
    caller gets a message naming the surface and the error instead of a
    silent pass.
    """
    baseline_path = recall_dir / "baseline.json"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    violations: list[str] = []
    for dataset, rows in baseline.get("datasets", {}).items():
        for surface, row in rows.items():
            run_ids = row.get("run_ids", {})
            for k_text, floor in row["recall_at_k"].items():
                run_id = run_ids.get(k_text, row["run_id"])
                try:
                    records = _records_for(recall_dir, dataset, surface, run_id)
                    measured = recall_at_k(records, int(k_text))
                except (OSError, ValueError) as exc:
                    violations.append(f"{dataset}/{surface} R@{k_text}: {exc}")
                    continue
                if measured < float(floor):
                    violations.append(
                        f"{dataset}/{surface} R@{k_text} fell to {measured:.3f} "
                        f"below floor {float(floor):.3f}"
                    )
    return violations


def _write_fixture_tree(
    recall_dir: Path,
    *,
    floors: dict[str, float],
    lines: list[str],
) -> None:
    """Write a minimal baseline/results tree for one surface."""
    (recall_dir / "results" / "toy" / "surface").mkdir(parents=True)
    (recall_dir / "results" / "toy" / "surface" / "r1.jsonl").write_text(
        "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8"
    )
    baseline: dict[str, Any] = {
        "datasets": {
            "toy": {
                "surface": {
                    "run_id": "r1",
                    "run_ids": dict.fromkeys(floors, "r1"),
                    "recall_at_k": floors,
                    "errors": 0,
                }
            }
        }
    }
    (recall_dir / "baseline.json").write_text(json.dumps(baseline), encoding="utf-8")


def test_empty_results_fail_the_floor() -> None:
    """A deliberately emptied result set fails instead of scoring zero."""
    with pytest.raises(ValueError, match="zero records"):
        recall_at_k([], 5)


def test_emptied_surface_results_fail_the_floor(tmp_path: Path) -> None:
    """An emptied committed result file fails the gate."""
    _write_fixture_tree(tmp_path, floors={"5": 0.5}, lines=[])

    violations = _floor_violations(tmp_path)

    assert len(violations) == 1
    assert violations[0].startswith("toy/surface R@5:")
    assert "zero records" in violations[0]


def test_below_floor_results_fail_the_floor(tmp_path: Path) -> None:
    """Committed results scoring below the recorded floor fail the gate."""
    record = {"id": "q1", "expected_rank": None}
    _write_fixture_tree(tmp_path, floors={"5": 0.5}, lines=[json.dumps(record)])

    violations = _floor_violations(tmp_path)

    assert violations == ["toy/surface R@5 fell to 0.000 below floor 0.500"]


def test_missing_results_file_fails_the_floor(tmp_path: Path) -> None:
    """A baseline naming a missing run fails rather than skipping."""
    _write_fixture_tree(tmp_path, floors={"5": 0.5}, lines=[])
    (tmp_path / "results" / "toy" / "surface" / "r1.jsonl").unlink()

    violations = _floor_violations(tmp_path)

    assert len(violations) == 1
    assert violations[0].startswith("toy/surface R@5:")
    assert "r1.jsonl" in violations[0]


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
    assert baseline.get("datasets") and any(
        rows for rows in baseline["datasets"].values()
    ), "baseline.json has no surface entries"

    assert _floor_violations(RECALL_DIR) == []
