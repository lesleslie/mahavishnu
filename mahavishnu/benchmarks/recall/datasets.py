"""Recall benchmark dataset loader (REQ-FLEETMEM-001).

A recall dataset is a JSONL file, one JSON object per line:

.. code-block:: json

    {"id": "q1", "query": "...", "expected_ids": ["a", "b"]}

``expected_ids`` are the ids the retrieval surface is expected to return,
most-preferred first; the runner records the rank of the first one that
appears in the surface's result list.

Datasets live in ``--dataset-dir`` (default: the ``datasets/`` directory
beside this module). A missing or malformed dataset is a
``dataset_fetch_failed`` condition: the caller exits non-zero and never
skips — a harness that cannot read its dataset must fail loudly.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

# req: REQ-FLEETMEM-001

if TYPE_CHECKING:
    from collections.abc import Sequence

#: Directory searched when a dataset is named rather than pathed.
DEFAULT_DATASET_DIR = Path(__file__).resolve().parent / "datasets"

#: Fixture datasets: named explicitly, never part of ``all`` and never
#: publishable as a baseline (see ``datasets/README.md``).
FIXTURE_DATASETS: frozenset[str] = frozenset({"smoke"})


class RecallDatasetLoadError(Exception):
    """A recall dataset could not be read, parsed, or held no questions."""

    def __init__(self, message: str, *, path: Path, line: int | None = None) -> None:
        """Record the offending path and, when known, the line number."""
        self.path = path
        self.line = line
        super().__init__(message)


class RecallQuestion(BaseModel):
    """One labelled recall question."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    query: str = Field(min_length=1)
    expected_ids: list[str] = Field(min_length=1)


def find_dataset(name: str, dataset_dir: Path | None = None) -> Path:
    """Resolve a dataset name (``smoke``) or a path to its JSONL file.

    A name with no ``.jsonl`` suffix is looked up under ``dataset_dir``
    (or ``DEFAULT_DATASET_DIR``); a path is taken as given.
    """
    candidate = Path(name).expanduser()
    if candidate.suffix == ".jsonl" or candidate.is_absolute():
        return candidate
    root = dataset_dir if dataset_dir is not None else DEFAULT_DATASET_DIR
    return root / f"{name}.jsonl"


def discover_datasets(
    dataset_dir: Path | None = None, *, include_fixtures: bool = False
) -> list[Path]:
    """Return labelled JSONL datasets in ``dataset_dir``, sorted by name.

    Fixture datasets (``FIXTURE_DATASETS``) are excluded unless
    ``include_fixtures`` is set: they are smoke fixtures, not a labelled
    benchmark, and must never become the published baseline.
    """
    root = dataset_dir if dataset_dir is not None else DEFAULT_DATASET_DIR
    return sorted(
        path
        for path in root.glob("*.jsonl")
        if path.is_file() and (include_fixtures or path.stem not in FIXTURE_DATASETS)
    )


def select_datasets(
    specs: Sequence[str], dataset_dir: Path | None = None
) -> list[Path]:
    """Expand dataset specs (``all``, a name, or a path) to dataset files.

    ``all`` selects only labelled datasets (not fixtures); a fixture is
    selected by naming it explicitly (``--dataset smoke``).
    """
    root = dataset_dir if dataset_dir is not None else DEFAULT_DATASET_DIR
    selected: list[Path] = []
    for spec in specs:
        if spec == "all":
            found = discover_datasets(dataset_dir)
            if not found:
                raise RecallDatasetLoadError(
                    f"dataset_fetch_failed: no labelled datasets in {root}; "
                    "place a dataset there or name a fixture explicitly",
                    path=root,
                )
            selected.extend(found)
        else:
            selected.append(find_dataset(spec, dataset_dir))
    unique: list[Path] = []
    for path in selected:
        if path not in unique:
            unique.append(path)
    return unique


def load_dataset(path: Path) -> list[RecallQuestion]:
    """Load and validate every question in the JSONL dataset at ``path``.

    Raises:
        RecallDatasetLoadError: If the file is missing, a line is not valid
            JSON, a line does not validate as a question, or the file holds
            no questions.
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RecallDatasetLoadError(
            f"dataset_fetch_failed: {path}: cannot read dataset ({exc})",
            path=path,
        ) from exc

    questions: list[RecallQuestion] = []
    for lineno, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload: Any = json.loads(line)
        except json.JSONDecodeError as exc:
            raise RecallDatasetLoadError(
                f"{path}: line {lineno}: invalid JSON ({exc.msg})",
                path=path,
                line=lineno,
            ) from exc
        try:
            questions.append(RecallQuestion.model_validate(payload))
        except ValidationError as exc:
            raise RecallDatasetLoadError(
                f"{path}: line {lineno}: invalid question "
                f"({exc.error_count()} validation error(s))",
                path=path,
                line=lineno,
            ) from exc

    if not questions:
        raise RecallDatasetLoadError(f"{path}: contains no questions", path=path)
    return questions
