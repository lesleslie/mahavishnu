"""Recall benchmark runner (REQ-FLEETMEM-001).

Usage::

    python -m mahavishnu.benchmarks.recall.run --dataset smoke --surface all
    python -m mahavishnu.benchmarks.recall.run --dataset all --publish

The runner queries the live MCP surfaces, writes one JSONL file per
(dataset, surface) under ``results/<dataset>/<surface>/<run_id>.jsonl``
with one record per question, and prints the R@k aggregate.

``--publish`` updates ``baseline.json`` and ``RESULTS.md`` from the run.
The baseline is the only artefact a gate reads; per-question files are
evidence. Publishing **refuses** a run that is partial (``--limit``), that
had surface errors, or whose recall sits below the floor already on file
(reason ``recall_floor_violated``) — a degraded run never lowers the
baseline.

A dataset that cannot be read exits 2 with ``dataset_fetch_failed`` —
never a skip. Surface call failures are recorded per question and count
as misses; they block publishing (exit 1) but not the run itself.

Exit codes: 0 completed, 1 publish refused / recall floor violated,
2 dataset_fetch_failed or invalid publish flags.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime
import json
import logging
from pathlib import Path
import sys
from typing import TYPE_CHECKING, Any

from mahavishnu.benchmarks.recall.datasets import (
    FIXTURE_DATASETS,
    RecallDatasetLoadError,
    RecallQuestion,
    load_dataset,
    select_datasets,
)
from mahavishnu.benchmarks.recall.feed import record_publish
from mahavishnu.benchmarks.recall.metrics import get_recall_metrics
from mahavishnu.benchmarks.recall.scoring import rank_of_first_match, recall_at_k
from mahavishnu.benchmarks.recall.surfaces import (
    Surface,
    SurfaceCallError,
    call_surface,
    select_surfaces,
)

# req: REQ-FLEETMEM-001

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

logger = logging.getLogger(__name__)

RESULTS_DIR = Path(__file__).resolve().parent / "results"
BASELINE_PATH = Path(__file__).resolve().parent / "baseline.json"
REPORT_PATH = Path(__file__).resolve().parent / "RESULTS.md"
DEFAULT_KS = (5, 10)

#: Published in ``RESULTS.md``: how the repo-local floor gate is run.
#:
#: Crackerjack runs pytest over ``tests/`` only under ``-t``, so the gate
#: is collected by ``crackerjack run -t`` (use ``--full-tests`` when the
#: benchmark data changed, because the default ``--testmon`` selects by
#: changed Python source). The fast merge gate
#: (``crackerjack run -v -f``) runs hooks compiled into the installed
#: Crackerjack package and has no repository-local hook slot in 0.97.3,
#: so it does not run this gate.
GATE_SECTION: tuple[str, ...] = (
    "## Gate",
    "",
    "`tests/benchmarks/test_recall_floor.py` recomputes each surface's R@k",
    "from the committed per-question records and fails when one is missing,",
    "empty, or below its floor in `baseline.json`. Run it with:",
    "",
    "```bash",
    "pytest tests/benchmarks/test_recall_floor.py --no-cov",
    "crackerjack run -t --full-tests   # runs tests/, including the floor gate",
    "```",
    "",
    "`crackerjack run -v -f` runs fast hooks only and has no",
    "repository-local hook slot in Crackerjack 0.97.3, so it does not run",
    "this gate.",
)

#: Published in ``RESULTS.md``: the pre-spine control and the delta the
#: plan asks for.
#:
#: The fleet spine
#: (``docs/plans/2026-11-19-fleet-standardisation.md``) had already landed
#: its embedding-chain, width and corpus work before the first recall
#: baseline was measured and published on 2026-12-27. No pre-spine run
#: was captured, so the control is unavailable and the delta cannot be
#: computed; the post-spine figures are the reference point.
SPINE_CONTROL_SECTION: tuple[str, ...] = (
    "## Spine control and delta",
    "",
    "- **Pre-spine control: unavailable.** The fleet spine's embedding",
    "  chain landed 2026-12-21 and Oneiric 0.43.0 with the consumer pins",
    "  landed 2026-12-27, before the first recall baseline was measured and",
    "  published on 2026-12-27. No pre-spine run was captured, so there is",
    "  no control number. The 2026-12-26 two-question probe that returned",
    "  no ids was a non-measurement, not a baseline.",
    "- **Post-spine baseline:** the table above — the three",
    "  LongMemEval-oracle surfaces, measured 2026-12-27 on isolated servers",
    "  loaded with the corpus under its exact ids (see the plan's Progress",
    "  Notes). The spine plan is still `partial`: its live `warm.db`",
    "  rebuild and server restart remain open.",
    "- **Delta (post-spine minus pre-spine): not computable** — the",
    "  pre-spine control is unavailable. The post-spine table is the",
    "  reference point for the next re-run; record the measured change here",
    "  when one is published.",
)


class PublishRefusedError(RuntimeError):
    """A run was not publishable as the baseline."""

    def __init__(self, reason: str, message: str) -> None:
        """Record the machine-readable reason and the human message."""
        self.reason = reason
        super().__init__(message)


def _utc_now() -> datetime:
    """Return the current UTC time (seam for tests)."""
    return datetime.now(UTC)


async def run_surface(
    dataset: str,
    questions: Sequence[RecallQuestion],
    surface: Surface,
    *,
    search_limit: int,
    call: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    """Run every question in ``questions`` against one surface."""
    if call is None:
        call = call_surface
    records: list[dict[str, Any]] = []
    for question in questions:
        record: dict[str, Any] = {
            "id": question.id,
            "query": question.query,
            "expected_ids": list(question.expected_ids),
            "returned_ids": [],
            "expected_rank": None,
            "surface": surface.name,
            "dataset": dataset,
        }
        try:
            returned = await call(surface, question.query, search_limit)
        except SurfaceCallError as exc:
            record["error"] = str(exc)
            logger.warning(
                "recall.question.failed surface=%s dataset=%s id=%s error=%s",
                surface.name,
                dataset,
                question.id,
                exc,
            )
        else:
            record["returned_ids"] = list(returned)
            record["expected_rank"] = rank_of_first_match(
                question.expected_ids, returned
            )
        records.append(record)
    return records


def write_records(
    records: Sequence[dict[str, Any]],
    results_dir: Path,
    dataset: str,
    surface: str,
    run_id: str,
) -> Path:
    """Write per-question records to the results tree and return the path."""
    directory = results_dir / dataset / surface
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{run_id}.jsonl"
    lines = [json.dumps(record, sort_keys=True) for record in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def aggregate(records: Sequence[dict[str, Any]], ks: Sequence[int]) -> dict[int, float]:
    """Return ``{k: R@k}`` for one (dataset, surface) record set."""
    return {k: recall_at_k(records, k) for k in ks}


def _load_baseline(path: Path) -> dict[str, Any]:
    """Read the baseline file.

    Absence is an empty baseline. An existing but unreadable or malformed
    file is a refusal, not an empty baseline: resetting the floors would
    let a degraded run publish over them.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"datasets": {}}
    except OSError as exc:
        raise PublishRefusedError(
            "baseline_unreadable", f"cannot read baseline {path}: {exc}"
        ) from exc
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise PublishRefusedError(
            "baseline_unreadable", f"baseline {path} is not valid JSON: {exc}"
        ) from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("datasets"), dict):
        raise PublishRefusedError(
            "baseline_unreadable",
            f"baseline {path} has no datasets mapping",
        )
    for dataset, rows in raw["datasets"].items():
        if not isinstance(rows, dict) or not all(
            isinstance(row, dict) for row in rows.values()
        ):
            raise PublishRefusedError(
                "baseline_unreadable",
                f"baseline {path}: dataset {dataset!r} is not a surface mapping",
            )
    return raw


def _validate_publishable(results: Sequence[dict[str, Any]]) -> None:
    """Refuse empty, fixture, or error-carrying result sets."""
    if not results:
        raise PublishRefusedError("no_results", "no results to publish")
    for entry in results:
        if entry["dataset"] in FIXTURE_DATASETS:
            raise PublishRefusedError(
                "fixture_dataset",
                f"{entry['dataset']} is a fixture, not a labelled dataset; "
                "it cannot become the baseline",
            )
        if entry.get("errors"):
            raise PublishRefusedError(
                "surface_errors",
                f"{entry['dataset']}/{entry['surface']} had "
                f"{entry['errors']} surface error(s); refusing to publish",
            )


def _existing_rows(existing: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return previous recall floors and run_ids from an existing row."""
    if not isinstance(existing, dict):
        return {}, {}
    previous = existing.get("recall_at_k")
    previous_runs = existing.get("run_ids")
    return (
        previous if isinstance(previous, dict) else {},
        previous_runs if isinstance(previous_runs, dict) else {},
    )


def _check_recall_floors(
    dataset: str,
    surface: str,
    measured: dict[str, Any],
    previous: dict[str, Any],
) -> None:
    """Refuse a measured recall value below the floor already on file."""
    for k, value in measured.items():
        floor = previous.get(k)
        if floor is not None and float(value) < float(floor):
            raise PublishRefusedError(
                "recall_floor_violated",
                f"{dataset}/{surface} R@{k}={float(value):.3f} is below "
                f"the floor {float(floor):.3f}",
            )


def _merge_result(datasets: dict[str, Any], entry: dict[str, Any]) -> None:
    """Merge one (dataset, surface) result into the baseline mapping."""
    dataset = entry["dataset"]
    surface = entry["surface"]
    dataset_rows = datasets.setdefault(dataset, {})
    previous, previous_runs = _existing_rows(dataset_rows.get(surface))
    measured = {str(k): value for k, value in entry["recall_at_k"].items()}
    _check_recall_floors(dataset, surface, measured, previous)
    run_ids = {**previous_runs, **dict.fromkeys(measured, entry["run_id"])}
    dataset_rows[surface] = {
        "run_id": entry["run_id"],
        "run_ids": run_ids,
        "recall_at_k": {**previous, **measured},
        "errors": int(entry.get("errors", 0)),
    }


def _iter_surface_rows(
    datasets: dict[str, Any], *, sorted_order: bool = False
) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Yield (dataset, surface, row) for dict-shaped rows in the baseline."""
    dataset_names = sorted(datasets) if sorted_order else list(datasets)
    for dataset in dataset_names:
        rows = datasets[dataset]
        if not isinstance(rows, dict):
            continue
        surface_names = sorted(rows) if sorted_order else list(rows)
        for surface in surface_names:
            row = rows[surface]
            if isinstance(row, dict):
                yield dataset, surface, row


def _write_report(datasets: dict[str, Any], report_path: Path) -> None:
    """Render and atomically replace ``RESULTS.md`` from the baseline."""
    ks = sorted(
        {
            int(k)
            for _dataset, _surface, row in _iter_surface_rows(datasets)
            for k in row.get("recall_at_k", {})
        }
    )
    lines = [
        "# Recall benchmark results",
        "",
        "> Generated by `python -m mahavishnu.benchmarks.recall.run --dataset all --publish`.",
        "> The baseline is the only artefact a gate reads; per-question files are evidence.",
        "",
        "## Reproduction",
        "",
        "```bash",
        "python -m mahavishnu.benchmarks.recall.run --dataset all --publish",
        "```",
        "",
        "## Baseline",
        "",
        "| Dataset | Surface | " + " | ".join(f"R@{k}" for k in ks) + " | Run |",
        "|---|---|" + "---|" * len(ks) + "---|",
    ]
    for dataset, surface, row in _iter_surface_rows(datasets, sorted_order=True):
        values = row.get("recall_at_k", {})
        cells = [f"{float(values.get(str(k), 0.0)):.3f}" for k in ks]
        lines.append(
            f"| {dataset} | {surface} | "
            + " | ".join(cells)
            + f" | {row.get('run_id', '—')} |"
        )
    lines.extend(("", *GATE_SECTION, "", *SPINE_CONTROL_SECTION))
    report_tmp = report_path.with_name(report_path.name + ".tmp")
    report_tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    report_tmp.replace(report_path)


def _record_publish_metrics(datasets: dict[str, Any]) -> None:
    """Report the published entity count and floors to the recall feed."""
    entity_count = sum(
        len(rows) for rows in datasets.values() if isinstance(rows, dict)
    )
    floors: dict[str, float] = {}
    for dataset, surface, row in _iter_surface_rows(datasets):
        for k, value in row.get("recall_at_k", {}).items():
            floors[f"{dataset}/{surface}/R@{k}"] = float(value)
    record_publish(entity_count, floors=floors)


def publish(
    results: Sequence[dict[str, Any]],
    *,
    baseline_path: Path | None = None,
    report_path: Path | None = None,
) -> None:
    """Merge this run into ``baseline.json`` and render ``RESULTS.md``."""
    if baseline_path is None:
        baseline_path = BASELINE_PATH
    if report_path is None:
        report_path = REPORT_PATH
    _validate_publishable(results)
    baseline = _load_baseline(baseline_path)
    datasets = baseline["datasets"]
    for entry in results:
        _merge_result(datasets, entry)
    tmp_path = baseline_path.with_name(baseline_path.name + ".tmp")
    tmp_path.write_text(
        json.dumps(baseline, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    tmp_path.replace(baseline_path)
    _write_report(datasets, report_path)
    _record_publish_metrics(datasets)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """Parse the runner's command line."""
    parser = argparse.ArgumentParser(
        prog="python -m mahavishnu.benchmarks.recall.run",
        description="Run the recall benchmark against the live MCP surfaces.",
    )
    parser.add_argument(
        "--dataset",
        action="append",
        default=None,
        help="Dataset name, path, or 'all' (default: all)",
    )
    parser.add_argument(
        "--surface",
        action="append",
        default=None,
        help="Surface name or 'all' (default: all)",
    )
    parser.add_argument(
        "--limit", type=int, default=None, help="Max questions per dataset"
    )
    parser.add_argument(
        "--k",
        action="append",
        type=int,
        default=None,
        help="Rank cutoff to report (repeatable; default: 5, 10)",
    )
    parser.add_argument(
        "--search-limit",
        type=int,
        default=None,
        help="Results requested from each surface (default: max k)",
    )
    parser.add_argument(
        "--dataset-dir", type=Path, default=None, help="Directory of datasets"
    )
    parser.add_argument(
        "--results-dir", type=Path, default=RESULTS_DIR, help="Where records go"
    )
    parser.add_argument("--run-id", default=None, help="Run identifier (default: UTC)")
    parser.add_argument(
        "--publish",
        action="store_true",
        help="Update baseline.json and RESULTS.md from this run",
    )
    return parser.parse_args(argv)


async def _run(args: argparse.Namespace) -> list[dict[str, Any]]:
    """Execute the benchmark for the parsed arguments."""
    dataset_specs = args.dataset or ["all"]
    ks = tuple(sorted(set(args.k or DEFAULT_KS)))
    search_limit = args.search_limit or max(ks)
    run_id = args.run_id or _utc_now().strftime("%Y%m%dT%H%M%SZ")

    paths = select_datasets(dataset_specs, args.dataset_dir)
    surfaces = select_surfaces(args.surface)

    metrics = get_recall_metrics()
    results: list[dict[str, Any]] = []
    for path in paths:
        questions = load_dataset(path)
        if args.limit is not None:
            questions = questions[: args.limit]
        dataset_name = path.stem
        for surface in surfaces:
            logger.info(
                "recall.run.started surface=%s dataset=%s questions=%d",
                surface.name,
                dataset_name,
                len(questions),
            )
            records = await run_surface(
                dataset_name,
                questions,
                surface,
                search_limit=search_limit,
            )
            out_path = write_records(
                records, args.results_dir, dataset_name, surface.name, run_id
            )
            recall = aggregate(records, ks)
            errors = sum(1 for record in records if record.get("error"))
            for k, value in recall.items():
                metrics.set_recall(surface.name, dataset_name, k, value)
            logger.info(
                "recall.run.completed surface=%s dataset=%s recall=%s records=%s",
                surface.name,
                dataset_name,
                {str(k): round(v, 4) for k, v in recall.items()},
                out_path,
            )
            print(
                f"{dataset_name}\t{surface.name}\t"
                + "\t".join(f"R@{k}={recall[k]:.3f}" for k in ks)
            )
            results.append(
                {
                    "dataset": dataset_name,
                    "surface": surface.name,
                    "run_id": run_id,
                    "recall_at_k": recall,
                    "errors": errors,
                }
            )
    return results


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point: 0 completed, 1 publish refused, 2 dataset_fetch_failed."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = _parse_args(argv)
    if args.publish and args.limit is not None:
        print(
            "refusing to --publish with --limit: a partial run is not a baseline",
            file=sys.stderr,
        )
        return 2
    if args.limit is not None and args.limit < 1:
        print("--limit must be >= 1", file=sys.stderr)
        return 2
    if any(k < 1 for k in (args.k or ())):
        print("--k must be >= 1", file=sys.stderr)
        return 2
    if args.search_limit is not None and args.search_limit < 1:
        print("--search-limit must be >= 1", file=sys.stderr)
        return 2
    try:
        results = asyncio.run(_run(args))
    except RecallDatasetLoadError as exc:
        logger.error("recall.dataset_fetch_failed path=%s error=%s", exc.path, exc)
        print(f"dataset_fetch_failed: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"invalid arguments: {exc}", file=sys.stderr)
        return 2
    if args.publish:
        try:
            publish(results)
        except PublishRefusedError as exc:
            logger.error("recall.publish_refused reason=%s error=%s", exc.reason, exc)
            print(f"{exc.reason}: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
