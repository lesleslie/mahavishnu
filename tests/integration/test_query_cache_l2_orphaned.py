#!/usr/bin/env python3
"""Cross-component orphan test for Phase A cache consolidation.

Per spec §6.1 "Demonstrable by" gate: greps ``query_cache_l2`` across
session-buddy and akosha trees. Tasks 1, 2, 3 have removed the L2
DuckDB infrastructure:

- Task 1 (session-buddy ``23f7837b`` + ``ab798400``) rewrote
  QueryCacheManager to delegate to MemoryCacheAdapter and deleted the
  L2 DuckDB plumbing.
- Task 2 (session-buddy ``a1b30b1d``) deleted the duplicate
  CREATE TABLE block in ``reflection_adapter_oneiric.py`` and the
  ``"query_cache_l2"`` string in its reset_database() list.
- Task 3 (akosha ``c772de1`` + ``f1b1050``) introduced CacheManager
  over MemoryCacheAdapter without creating any ``query_cache_l2``
  references.

This CI gate catches any regression of those deletions.

REQ traceability: REQ-OSUB-A-001 (substitution), REQ-OSUB-A-002 (L2 removal).
"""

from __future__ import annotations

import subprocess

import pytest
from scripts.bodai_paths import resolve_projects_root

#: The projects root -- the directory that holds the fleet checkouts.
#: Resolved through the shared chain so this path is correct on every
#: machine rather than correct on one (see ``scripts/bodai_paths``).
PROJECTS_ROOT = resolve_projects_root()


@pytest.mark.req(["REQ-OSUB-A-001", "REQ-OSUB-A-002"])
def test_no_path_reads_or_writes_query_cache_l2() -> None:
    """Per spec §6.1 — no production path references query_cache_l2 after Phase A.

    Scoped to package source roots (session_buddy/session_buddy/ +
    akosha/akosha/). Tests, archived docs, and stale worktrees
    intentionally out of scope — those paths assert absence or
    document history, not the production state.

    SQL migrations are excluded too, and must be. session-buddy's
    ``2026_10_11_uuid7_consolidation`` migration DROPs the vestigial
    ``query_cache_l2`` table (with a matching down-migration that
    re-creates it), so the name necessarily appears there. A drop
    migration naming the table it drops is the migration working, not
    the vestigial table being live. No non-SQL path references it.
    """
    result = subprocess.run(
        [
            "grep",
            "-rn",
            "--exclude-dir=migrations",
            "query_cache_l2",
            str(PROJECTS_ROOT / "session-buddy" / "session_buddy"),
            str(PROJECTS_ROOT / "akosha" / "akosha"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.stdout == "", f"query_cache_l2 still referenced:\n{result.stdout}"
