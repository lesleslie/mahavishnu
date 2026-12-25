"""Recall benchmark harness (REQ-FLEETMEM-001).

Measures retrieval quality of the live MCP surfaces an agent actually
calls, per question, against a labelled dataset. See
``docs/plans/2026-11-20-fleet-memory-retrieval-quality.md`` Phase 1.

Entry point: ``python -m mahavishnu.benchmarks.recall.run``.

Still open before Phase 1's exit criteria are met:

- labelled datasets (LongMemEval / LoCoMo) and a published baseline —
  no dataset, so no ``baseline.json`` / ``RESULTS.md`` yet;
- the ``recall_benchmark`` health-feed entry on ``/health``;
- a Crackerjack hook so the floor gate runs inside ``crackerjack run -v -f``
  (pytest alone runs under ``-t``);
- the ``akosha_search_code_patterns`` surface, deliberately omitted: it is
  code search, not memory retrieval (see ``surfaces.py``).
"""

from mahavishnu.benchmarks.recall.datasets import (
    DEFAULT_DATASET_DIR,
    RecallDatasetLoadError,
    RecallQuestion,
    find_dataset,
    load_dataset,
    select_datasets,
)
from mahavishnu.benchmarks.recall.scoring import rank_of_first_match, recall_at_k

__all__ = [
    "DEFAULT_DATASET_DIR",
    "RecallDatasetLoadError",
    "RecallQuestion",
    "find_dataset",
    "load_dataset",
    "rank_of_first_match",
    "recall_at_k",
    "select_datasets",
]
