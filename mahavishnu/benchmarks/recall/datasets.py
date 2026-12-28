"""Recall benchmark dataset loader (REQ-FLEETMEM-001).

A recall dataset is a JSONL file, one JSON object per line:

.. code-block:: json

    {"id": "q1", "query": "...", "expected_ids": ["a", "b"]}

``expected_ids`` are the ids the retrieval surface is expected to return,
most-preferred first; the runner records the rank of the first one that
appears in the surface's result list.

Two raw public-dataset formats are also read from a ``.json`` file (the
shapes the upstream datasets ship in):

- LongMemEval (``longmemeval_oracle.json``): a list of question objects with
  ``question_id``, ``question`` and ``answer_session_ids``.
- LoCoMo (``locomo10.json``): a list of conversation objects with
  ``sample_id`` and a ``qa`` list whose entries carry ``question`` and
  ``evidence`` dialogue-turn ids (``D1:3``), scoped to
  ``<sample_id>:<dia_id>``. A question with an empty ``evidence`` list is
  unlabelled and skipped.

A raw dataset's labels are ids of *its own* corpus. They only score against
a surface once that corpus has been indexed into it under the same ids; the
harness does not ingest a corpus.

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

from mahavishnu.benchmarks.recall.corpus import scope_locomo_id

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
    """Resolve a dataset name (``smoke``) or a path to its dataset file.

    A name with no suffix is looked up under ``dataset_dir`` (or
    ``DEFAULT_DATASET_DIR``) as ``<name>.jsonl``, falling back to
    ``<name>.json`` when only that exists; a path is taken as given.
    """
    candidate = Path(name).expanduser()
    if candidate.suffix in {".jsonl", ".json"} or candidate.is_absolute():
        return candidate
    root = dataset_dir if dataset_dir is not None else DEFAULT_DATASET_DIR
    jsonl = root / f"{name}.jsonl"
    raw_json = root / f"{name}.json"
    if not jsonl.exists() and raw_json.exists():
        return raw_json
    return jsonl


def discover_datasets(
    dataset_dir: Path | None = None, *, include_fixtures: bool = False
) -> list[Path]:
    """Return labelled JSONL/JSON datasets in ``dataset_dir``, sorted by name.

    Fixture datasets (``FIXTURE_DATASETS``) are excluded unless
    ``include_fixtures`` is set: they are smoke fixtures, not a labelled
    benchmark, and must never become the published baseline.
    """
    root = dataset_dir if dataset_dir is not None else DEFAULT_DATASET_DIR
    paths = [
        path
        for pattern in ("*.jsonl", "*.json")
        for path in root.glob(pattern)
        if path.is_file() and (include_fixtures or path.stem not in FIXTURE_DATASETS)
    ]
    return sorted(paths)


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


def _string_list(value: Any) -> list[str]:
    """Return the non-empty strings in a list value, or ``[]`` for anything else."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item]


def _read_json(path: Path) -> Any:
    """Read and parse a whole JSON file.

    Raises:
        RecallDatasetLoadError: If the file cannot be read or is not valid JSON.
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RecallDatasetLoadError(
            f"dataset_fetch_failed: {path}: cannot read dataset ({exc})",
            path=path,
        ) from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RecallDatasetLoadError(
            f"{path}: invalid JSON ({exc.msg})",
            path=path,
        ) from exc


def parse_longmemeval(
    payload: Any, *, path: Path | None = None
) -> list[RecallQuestion]:
    """Convert a LongMemEval question list into :class:`RecallQuestion` rows.

    One row per question: ``question_id`` is the id, ``question`` the query
    and ``answer_session_ids`` the expected ids (the haystack sessions the
    answer rests on). A question without a non-empty ``answer_session_ids``
    list is not labelled and fails the load.

    Raises:
        RecallDatasetLoadError: If the payload is not a non-empty list or a
            question is missing its id, query or expected ids.
    """
    where = path or Path("longmemeval")
    label = str(where)
    if not isinstance(payload, list) or not payload:
        raise RecallDatasetLoadError(
            f"{label}: expected a non-empty list of questions", path=where
        )
    questions: list[RecallQuestion] = []
    for index, item in enumerate(payload):
        if not isinstance(item, dict):
            raise RecallDatasetLoadError(
                f"{label}: item {index}: expected a question object", path=where
            )
        qid = item.get("question_id")
        query = item.get("question")
        expected = _string_list(item.get("answer_session_ids"))
        if not isinstance(qid, str) or not qid:
            raise RecallDatasetLoadError(
                f"{label}: item {index}: missing question_id", path=where
            )
        if not isinstance(query, str) or not query.strip():
            raise RecallDatasetLoadError(
                f"{label}: item {index}: missing question", path=where
            )
        if not expected:
            raise RecallDatasetLoadError(
                f"{label}: item {index}: missing answer_session_ids", path=where
            )
        questions.append(RecallQuestion(id=qid, query=query, expected_ids=expected))
    return questions


def parse_locomo(payload: Any, *, path: Path | None = None) -> list[RecallQuestion]:
    """Convert LoCoMo conversations into :class:`RecallQuestion` rows.

    Each conversation's ``qa`` entries become questions. The id is
    ``<sample_id>:<qa index>``, the query is ``question`` and the expected
    ids are sample-scoped ``evidence`` dialogue-turn ids
    (``<sample_id>:<dia_id>``) — the ids a surface must return. A question
    whose ``evidence`` list is empty is unlabelled and skipped.

    Raises:
        RecallDatasetLoadError: If the payload is not a list, a conversation
            is malformed, or no labelled question is found.
    """
    where = path or Path("locomo")
    label = str(where)
    if not isinstance(payload, list) or not payload:
        raise RecallDatasetLoadError(
            f"{label}: expected a non-empty list of conversations", path=where
        )
    questions: list[RecallQuestion] = []
    for index, conversation in enumerate(payload):
        if not isinstance(conversation, dict):
            raise RecallDatasetLoadError(
                f"{label}: conversation {index}: expected an object", path=where
            )
        sample_id = conversation.get("sample_id")
        qa = conversation.get("qa")
        if not isinstance(sample_id, str) or not sample_id:
            raise RecallDatasetLoadError(
                f"{label}: conversation {index}: missing sample_id", path=where
            )
        if not isinstance(qa, list):
            raise RecallDatasetLoadError(
                f"{label}: conversation {index}: missing qa list", path=where
            )
        for qa_index, item in enumerate(qa):
            if not isinstance(item, dict):
                raise RecallDatasetLoadError(
                    f"{label}: conversation {index} qa {qa_index}: expected an object",
                    path=where,
                )
            query = item.get("question")
            if not isinstance(query, str) or not query.strip():
                raise RecallDatasetLoadError(
                    f"{label}: conversation {index} qa {qa_index}: missing question",
                    path=where,
                )
            expected = [
                scope_locomo_id(sample_id, dia_id)
                for dia_id in _string_list(item.get("evidence"))
            ]
            if not expected:
                continue  # an unlabelled question cannot be scored
            questions.append(
                RecallQuestion(
                    id=f"{sample_id}:{qa_index}", query=query, expected_ids=expected
                )
            )
    if not questions:
        raise RecallDatasetLoadError(
            f"{label}: contains no labelled questions", path=where
        )
    return questions


def _is_raw_json_dataset(payload: Any) -> bool:
    """Return whether a JSON document is a supported raw dataset shape."""
    return isinstance(payload, list) and bool(payload) and isinstance(payload[0], dict)


def _parse_raw_json(payload: Any, path: Path) -> list[RecallQuestion]:
    """Dispatch a raw public-dataset JSON document by its shape.

    Raises:
        RecallDatasetLoadError: If the document matches neither shape.
    """
    if _is_raw_json_dataset(payload):
        first = payload[0]
        if "question_id" in first or "answer_session_ids" in first:
            return parse_longmemeval(payload, path=path)
        if "sample_id" in first and "qa" in first:
            return parse_locomo(payload, path=path)
    if isinstance(payload, list) and not payload:
        raise RecallDatasetLoadError(f"{path}: contains no questions", path=path)
    raise RecallDatasetLoadError(
        f"{path}: unsupported JSON dataset shape; expected a LongMemEval question "
        "list (question_id/answer_session_ids) or a LoCoMo conversation list "
        "(sample_id/qa)",
        path=path,
    )


def load_dataset(path: Path) -> list[RecallQuestion]:
    """Load and validate every question in the dataset at ``path``.

    A ``.jsonl`` file is read as harness JSONL, one question per line. A
    ``.json`` file is read as a raw LongMemEval or LoCoMo document and
    converted (:func:`parse_longmemeval`, :func:`parse_locomo`).

    Raises:
        RecallDatasetLoadError: If the file is missing, a line or document is
            not valid JSON, a question does not validate, the JSON shape is
            unsupported, or the file holds no questions.
    """
    if path.suffix == ".json":
        return _parse_raw_json(_read_json(path), path)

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
