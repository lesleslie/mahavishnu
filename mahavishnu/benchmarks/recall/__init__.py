"""Recall benchmark harness (REQ-FLEETMEM-001).

Measures retrieval quality of the live MCP surfaces an agent actually
calls, per question, against a labelled dataset. See
``docs/plans/2026-11-20-fleet-memory-retrieval-quality.md`` Phase 1.

Entry point: ``python -m mahavishnu.benchmarks.recall.run``.

The repo-local floor gate is ``tests/benchmarks/test_recall_floor.py``:
it recomputes each surface's R@k from the committed per-question records
and fails when one is missing, empty, or below its floor in
``baseline.json``. It is a pytest test under ``tests/``, so
``crackerjack run -t`` collects it when Crackerjack runs the test suite
(use ``--full-tests`` when the benchmark data changed, because the
default ``--testmon`` selects by changed Python source). The fast merge
gate (``crackerjack run -v -f``) runs hooks compiled into the installed
Crackerjack package and has no repository-local hook slot in 0.97.3, so
it does not run this gate; run
``pytest tests/benchmarks/test_recall_floor.py --no-cov`` directly when
a change touches the benchmark artefacts.

The ``akosha_search_code_patterns`` surface is deliberately omitted: it is
code search, not memory retrieval (see ``surfaces.py``).
"""

from mahavishnu.benchmarks.recall.datasets import (
    DEFAULT_DATASET_DIR,
    RecallDatasetLoadError,
    RecallQuestion,
    find_dataset,
    load_dataset,
    parse_locomo,
    parse_longmemeval,
    select_datasets,
)
from mahavishnu.benchmarks.recall.scoring import rank_of_first_match, recall_at_k

__all__ = [
    "DEFAULT_DATASET_DIR",
    "RecallDatasetLoadError",
    "RecallQuestion",
    "find_dataset",
    "load_dataset",
    "parse_locomo",
    "parse_longmemeval",
    "rank_of_first_match",
    "recall_at_k",
    "select_datasets",
]
