"""Run-storage backends for the eval framework (REQ-EVAL-002).

The ``mahavishnu.eval.storage`` entry-point group is gone. The fleet's SQLite
backend is kept and obtained by direct construction:

    from mahavishnu.core.eval.storage_backends import SqliteEvalStorage

    storage = SqliteEvalStorage(db_path=settings.db_path)
"""

from __future__ import annotations

from mahavishnu.core.errors import EvalStorageError

from .sqlite import SqliteEvalStorage

STORAGE_BACKEND_NAME = "mahavishnu.sqlite"


def build_storage(name: str, db_path: str) -> SqliteEvalStorage:
    """Build the named storage backend.

    Args:
        name: The storage backend name (only ``mahavishnu.sqlite`` ships).
        db_path: Path to the SQLite database.

    Returns:
        The storage backend.

    Raises:
        EvalStorageError: If the name is not a published storage backend.
    """
    if name == STORAGE_BACKEND_NAME:
        return SqliteEvalStorage(db_path=db_path)
    raise EvalStorageError(
        f"unknown storage backend {name!r}; available: {STORAGE_BACKEND_NAME}",
        details={"name": name, "available": [STORAGE_BACKEND_NAME]},
    )


__all__ = ["STORAGE_BACKEND_NAME", "SqliteEvalStorage", "build_storage"]
