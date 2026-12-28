"""Load raw benchmark corpora into indexable documents with canonical ids.

LongMemEval's expected ids are haystack session ids; LoCoMo's are dialogue
turn ``dia_id`` values scoped by ``sample_id`` (``<sample_id>:<dia_id>``),
because ``dia_id`` repeats across conversations (each sample starts at
``D1:1``). The recall harness scores against those ids, so a feeder must
index each corpus document under the exact id the dataset uses.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path


class CorpusLoadError(ValueError):
    """A corpus file does not have a supported raw dataset shape."""


@dataclass(frozen=True, slots=True)
class CorpusDocument:
    """One retrievable corpus document and its canonical dataset id."""

    id: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)


def scope_locomo_id(sample_id: str, dia_id: str) -> str:
    """Return the globally unique id for a LoCoMo dialogue turn."""
    return f"{sample_id.strip()}:{dia_id.strip()}"


def _text_content(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts = [_text_content(item) for item in value]
        return "\n".join(part for part in parts if part)
    if isinstance(value, dict):
        messages = value.get("messages")
        if messages is not None:
            return _text_content(messages)
        role = value.get("role") or value.get("speaker")
        text = value.get("content") or value.get("text") or ""
        text = text.strip() if isinstance(text, str) else str(text).strip()
        if text and isinstance(role, str) and role:
            return f"{role}: {text}"
        return text
    return ""


def _iter_dialogue_turns(value: Any) -> list[dict[str, Any]]:
    turns: list[dict[str, Any]] = []
    if isinstance(value, dict):
        if "dia_id" in value:
            turns.append(value)
            return turns
        for child in value.values():
            turns.extend(_iter_dialogue_turns(child))
    elif isinstance(value, list):
        for child in value:
            turns.extend(_iter_dialogue_turns(child))
    return turns


def parse_longmemeval_corpus(payload: Any) -> list[CorpusDocument]:
    """Extract haystack sessions as documents keyed by session id."""
    if not isinstance(payload, list):
        raise CorpusLoadError("LongMemEval corpus must be a list of questions")
    documents: list[CorpusDocument] = []
    seen: set[str] = set()
    for item in payload:
        if not isinstance(item, dict):
            continue
        ids = item.get("haystack_session_ids")
        sessions = item.get("haystack_sessions")
        ids = ids if isinstance(ids, list) else []
        sessions = sessions if isinstance(sessions, list) else []
        for index, session in enumerate(sessions):
            session_id = ids[index] if index < len(ids) else None
            if not isinstance(session_id, str) and isinstance(session, dict):
                session_id = session.get("session_id") or session.get("id")
            content = _text_content(session)
            if not isinstance(session_id, str):
                continue
            session_id = session_id.strip()
            if not session_id or not content or session_id in seen:
                continue
            seen.add(session_id)
            documents.append(
                CorpusDocument(
                    id=session_id,
                    content=content,
                    metadata={
                        "dataset": "longmemeval",
                        "question_id": item.get("question_id"),
                    },
                )
            )
    return documents


def parse_locomo_corpus(payload: Any) -> list[CorpusDocument]:
    """Extract LoCoMo dialogue turns keyed by sample-scoped turn id."""
    if not isinstance(payload, list):
        raise CorpusLoadError("LoCoMo corpus must be a list of samples")
    documents: list[CorpusDocument] = []
    seen: set[str] = set()
    for index, sample in enumerate(payload):
        if not isinstance(sample, dict):
            continue
        sample_id = sample.get("sample_id") or sample.get("id") or f"sample-{index}"
        sample_id = str(sample_id).strip() or f"sample-{index}"
        conversation = sample.get("conversation")
        if conversation is None:
            conversation = sample.get("dialogue")
        if conversation is None:
            continue
        for turn in _iter_dialogue_turns(conversation):
            dia_id = turn.get("dia_id") or turn.get("id")
            content = _text_content(turn)
            if not isinstance(dia_id, str):
                continue
            dia_id = dia_id.strip()
            if not dia_id or not content:
                continue
            scoped_id = scope_locomo_id(sample_id, dia_id)
            if scoped_id in seen:
                continue
            seen.add(scoped_id)
            documents.append(
                CorpusDocument(
                    id=scoped_id,
                    content=content,
                    metadata={
                        "dataset": "locomo",
                        "sample_id": sample_id,
                        "dia_id": dia_id,
                        "speaker": turn.get("speaker"),
                    },
                )
            )
    return documents


def parse_corpus(payload: Any) -> list[CorpusDocument]:
    """Detect and parse a supported raw benchmark corpus payload."""
    if isinstance(payload, dict):
        for key in ("conversations", "samples", "data"):
            if isinstance(payload.get(key), list):
                return parse_corpus(payload[key])
        if any(key in payload for key in ("conversation", "dialogue")):
            return parse_locomo_corpus([payload])
        if any(
            key in payload
            for key in ("haystack_sessions", "haystack_session_ids", "sessions")
        ):
            return parse_longmemeval_corpus([payload])
        raise CorpusLoadError("unrecognized corpus object shape")
    if not isinstance(payload, list):
        raise CorpusLoadError("corpus JSON must be a list or object")
    if not payload:
        return []
    if any(
        isinstance(item, dict) and ("conversation" in item or "dialogue" in item)
        for item in payload
    ):
        return parse_locomo_corpus(payload)
    if any(
        isinstance(item, dict)
        and any(
            key in item
            for key in ("haystack_sessions", "haystack_session_ids", "sessions")
        )
        for item in payload
    ):
        return parse_longmemeval_corpus(payload)
    raise CorpusLoadError("unrecognized corpus list shape")


def load_corpus(path: Path) -> list[CorpusDocument]:
    """Read a raw dataset file and return its canonical corpus documents."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CorpusLoadError(f"cannot read corpus {path}: {exc}") from exc
    if path.suffix == ".jsonl":
        payload: Any = []
        for line_number, line in enumerate(raw.splitlines(), 1):
            if not line.strip():
                continue
            try:
                payload.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise CorpusLoadError(
                    f"{path}:{line_number}: invalid JSON: {exc}"
                ) from exc
    else:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CorpusLoadError(f"{path}: invalid JSON: {exc}") from exc
    return parse_corpus(payload)


__all__ = [
    "CorpusDocument",
    "CorpusLoadError",
    "load_corpus",
    "parse_corpus",
    "parse_locomo_corpus",
    "parse_longmemeval_corpus",
    "scope_locomo_id",
]
