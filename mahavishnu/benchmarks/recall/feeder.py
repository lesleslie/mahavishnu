"""Feed benchmark corpus documents into the live retrieval surfaces.

The feeder never invents an id: it indexes each :class:`CorpusDocument` under
the dataset's own expected id so the recall benchmark can score hits. Akosha
stores the document in its canonical hot-store corpus (the fixed
``system_id="mahavishnu"`` filter used by ``akosha_search_all_systems``);
Session-Buddy stores it through its conversation writer with an explicit id.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Any

from mahavishnu.core.mcp_result import unwrap_call_tool_result

if TYPE_CHECKING:
    from mahavishnu.benchmarks.recall.corpus import CorpusDocument

#: The system_id ``akosha_search_all_systems`` queries. Corpus documents fed
#: into Akosha use this source so they are visible to the recall surface.
AKOSHA_CANONICAL_SYSTEM_ID = "mahavishnu"

#: ``akosha_generate_embedding`` validates text at 10,000 characters; the
#: stored document keeps its full text and only the embedding input is clipped.
AKOSHA_EMBEDDING_MAX_CHARS = 10_000

CallTool = Callable[[str, dict[str, Any]], Awaitable[Any]]


def _selected(
    documents: Sequence[CorpusDocument], limit: int | None
) -> list[CorpusDocument]:
    docs = list(documents)
    return docs if limit is None else docs[:limit]


def _error_from(result: Any) -> str:
    if isinstance(result, dict):
        return str(result.get("error") or result.get("message") or result)
    return str(result)


async def feed_akosha(
    documents: Sequence[CorpusDocument],
    call_tool: CallTool,
    *,
    dry_run: bool = False,
    limit: int | None = None,
) -> dict[str, Any]:
    """Feed documents into Akosha under their canonical ids."""
    docs = _selected(documents, limit)
    if dry_run:
        return {
            "target": "akosha",
            "dry_run": True,
            "documents": len(docs),
            "ids": [doc.id for doc in docs],
        }
    stored = 0
    failures: list[dict[str, str]] = []
    for doc in docs:
        try:
            embedding_result = unwrap_call_tool_result(
                await call_tool(
                    "akosha_generate_embedding",
                    {"text": doc.content[:AKOSHA_EMBEDDING_MAX_CHARS]},
                )
            )
            embedding = (
                embedding_result.get("embedding")
                if isinstance(embedding_result, dict)
                else None
            )
            if not isinstance(embedding, list):
                raise TypeError(f"embedding failed: {embedding_result!r}")
            metadata = {
                **doc.metadata,
                "source": AKOSHA_CANONICAL_SYSTEM_ID,
                "original_id": doc.id,
                "corpus_id": doc.id,
            }
            result = unwrap_call_tool_result(
                await call_tool(
                    "akosha_store_memory",
                    {
                        "memory_id": doc.id,
                        "text": doc.content,
                        "embedding": embedding,
                        "metadata": metadata,
                    },
                )
            )
            if isinstance(result, dict) and result.get("status") == "stored":
                stored += 1
            else:
                failures.append({"id": doc.id, "error": _error_from(result)})
        except Exception as exc:  # noqa: BLE001, RUF100 - feeder: record per-document failure without aborting batch
            failures.append({"id": doc.id, "error": f"{type(exc).__name__}: {exc}"})
    return {
        "target": "akosha",
        "dry_run": False,
        "documents": len(docs),
        "stored": stored,
        "failed": len(failures),
        "failures": failures,
    }


def _session_buddy_stored(result: Any, doc_id: str) -> bool:
    if isinstance(result, str):
        return "✅" in result
    if isinstance(result, dict):
        text = result.get("result") or result.get("message")
        if isinstance(text, str) and "✅" in text:
            return True
        return result.get("status") == "stored" or result.get("id") == doc_id
    return False


async def feed_session_buddy(
    documents: Sequence[CorpusDocument],
    call_tool: CallTool,
    *,
    dry_run: bool = False,
    limit: int | None = None,
    project: str = "recall-benchmark",
) -> dict[str, Any]:
    """Feed documents into Session-Buddy under their canonical ids."""
    docs = _selected(documents, limit)
    if dry_run:
        return {
            "target": "session-buddy",
            "dry_run": True,
            "documents": len(docs),
            "ids": [doc.id for doc in docs],
        }
    stored = 0
    failures: list[dict[str, str]] = []
    for doc in docs:
        try:
            metadata = {
                **doc.metadata,
                "original_id": doc.id,
                "corpus_id": doc.id,
            }
            result = unwrap_call_tool_result(
                await call_tool(
                    "session_buddy_store_conversation",
                    {
                        "content": doc.content,
                        "project": project,
                        "metadata": metadata,
                        "conversation_id": doc.id,
                    },
                )
            )
            if _session_buddy_stored(result, doc.id):
                stored += 1
            else:
                failures.append({"id": doc.id, "error": _error_from(result)})
        except Exception as exc:  # noqa: BLE001, RUF100 - feeder: record per-document failure without aborting batch
            failures.append({"id": doc.id, "error": f"{type(exc).__name__}: {exc}"})
    return {
        "target": "session-buddy",
        "dry_run": False,
        "documents": len(docs),
        "stored": stored,
        "failed": len(failures),
        "failures": failures,
    }


__all__ = [
    "AKOSHA_CANONICAL_SYSTEM_ID",
    "AKOSHA_EMBEDDING_MAX_CHARS",
    "CallTool",
    "feed_akosha",
    "feed_session_buddy",
]
