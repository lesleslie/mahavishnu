"""Dataset loaders for the eval framework.

The ``mahavishnu.eval.dataset_loaders`` entry-point group is gone: the JSONL
loader is constructed directly (:class:`JsonlDatasetLoader`).
"""

from __future__ import annotations

from .jsonl import JSONL_LOADER_NAME, JsonlDatasetLoader

__all__ = ["JSONL_LOADER_NAME", "JsonlDatasetLoader"]
