"""JSONL dataset loader (REQ-EVAL-002).

One JSON object per line, four keys per case:

.. code-block:: json

    {"id": "route-1", "input": "which selector?", "expected": "least_loaded", "metadata": {}}

The loader is a thin adapter over upstream :class:`pydantic_evals.Case`: it
validates the JSONL payload, maps the fleet's ``id``/``input``/``expected``
keys onto ``Case(name=..., inputs=..., expected_output=...)``, and keeps the
content hash as fleet metadata.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic_evals import Case

from mahavishnu.core.errors import EvalDatasetLoadError
from mahavishnu.core.eval._compat import hash_content
from mahavishnu.core.eval.dataset import Dataset

if TYPE_CHECKING:
    from pathlib import Path

JSONL_LOADER_NAME = "mahavishnu.jsonl"


class _JsonlCasePayload(BaseModel):
    """The on-disk shape of one JSONL case."""

    model_config = ConfigDict(extra="forbid")

    id: str
    input: str
    expected: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class JsonlDatasetLoader:
    """Loads a dataset from a JSONL file — one JSON object per line."""

    async def load(self, path: Path) -> Dataset:
        """Load the JSONL dataset at ``path``.

        Args:
            path: Path to the JSONL file.

        Returns:
            The loaded dataset.

        Raises:
            EvalDatasetLoadError: If the file is missing, a line is not
                valid JSON, a line does not validate as a case, two
                cases share an ``id``, or the file contains no cases.
        """
        # A read does not create directories. The earlier
        # ``path.parent.mkdir(parents=True, exist_ok=True)`` made the
        # loader a writer: naming a dataset that did not exist created
        # the directory tree leading to it. On a server-reachable path
        # that is an arbitrary-directory-creation primitive.
        try:
            raw = await asyncio.to_thread(path.read_text, encoding="utf-8")
        except OSError as exc:
            raise EvalDatasetLoadError(
                f"{path}: cannot read dataset ({exc})",
                details={"path": str(path)},
            ) from exc

        # Parsing and validating every line is CPU-bound over the whole
        # body; the parser is reachable from the MCP server's event loop,
        # so it runs in a worker thread like the read above.
        cases = await asyncio.to_thread(self._parse_cases, path, raw)
        if not cases:
            raise EvalDatasetLoadError(
                f"{path}: contains no cases",
                details={"path": str(path)},
            )

        return Dataset(
            name=path.stem,
            cases=cases,
            content_hash=await hash_content(raw),
            version="v0",
        )

    def _parse_cases(
        self, path: Path, raw: str
    ) -> list[Case[str, str, dict[str, Any]]]:
        """Parse the JSONL body into cases, naming the offending line."""
        cases: list[Case[str, str, dict[str, Any]]] = []
        seen_ids: dict[str, int] = {}
        for lineno, line in enumerate(raw.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                raise EvalDatasetLoadError(
                    f"{path}: line {lineno}: invalid JSON ({exc.msg})",
                    details={"path": str(path), "line": lineno},
                ) from exc
            case = self._build_case(path, lineno, payload)
            case_id = case.name or ""
            if case_id in seen_ids:
                first_line = seen_ids[case_id]
                raise EvalDatasetLoadError(
                    f"{path}: line {lineno}: duplicate case id {case_id!r} "
                    f"(first seen on line {first_line})",
                    details={
                        "path": str(path),
                        "line": lineno,
                        "id": case_id,
                        "first_line": first_line,
                    },
                )
            seen_ids[case_id] = lineno
            cases.append(case)
        return cases

    def _build_case(
        self, path: Path, lineno: int, payload: Any
    ) -> Case[str, str, dict[str, Any]]:
        """Build one case, naming the offending line on a validation failure."""
        try:
            parsed = _JsonlCasePayload.model_validate(payload)
        except ValidationError as exc:
            raise EvalDatasetLoadError(
                f"{path}: line {lineno}: invalid case "
                f"({exc.error_count()} validation error(s))",
                details={"path": str(path), "line": lineno},
            ) from exc
        return Case(
            name=parsed.id,
            inputs=parsed.input,
            expected_output=parsed.expected,
            metadata=parsed.metadata,
        )


__all__ = ["JSONL_LOADER_NAME", "JsonlDatasetLoader"]
