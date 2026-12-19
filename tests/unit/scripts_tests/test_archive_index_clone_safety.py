"""Regression tests for the archive index's clone safety.

**Why this exists.** The archive is untracked by policy
(``docs/decisions/2026-10-18-archive-completed-plans.md`` rule 3), so a
fresh clone holds almost none of it. The index used to render every
archived document as a markdown link anyway, so a clone carried hundreds
of links that resolve nowhere, and the merge gate's ``check-local-links``
hook failed on it -- exit 1, 421 broken links. Every worktree then needed
the archive copied in by hand just to run the gate.

The generator already knows which archive documents git tracks
(``tracked_archive_files()``) and already says so in the index's own note.
These tests hold it to using that knowledge when it renders: a tracked
document keeps a link, an untracked one carries its path as a code span.

**Why a fixture corpus.** The archive is gitignored, so a clean checkout
holds none of it and no machine-independent test can assert anything about
the live corpus. These tests drive the renderer directly with a synthetic
row, so they assert the rule rather than this machine's archive.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from scripts import regenerate_archive_index as archive_index


def _row(**overrides: Any) -> dict[str, Any]:
    """One archived document, as :func:`collect` returns it."""
    row: dict[str, Any] = {
        "archive": "plans/.archive",
        "lifecycle": "plans-archive-policy",
        "path": "docs/plans/.archive/2026-10-04-example.md",
        "link": "plans/.archive/2026-10-04-example.md",
        "title": "Example plan",
        "status": "shipped",
        "role": "implementation",
        "kind": "plan",
        "date": "2026-10-04",
        "topic": "example",
        "superseded_by": "",
        "tracked": False,
    }
    row.update(overrides)
    return row


def _archive_links(content: str) -> list[str]:
    """The archive paths this content renders as live markdown links."""
    links = re.findall(r"\[([^\]]+)\]\(([^)\s]+)\)", content)
    return [target for _title, target in links if ".archive/" in target]


def _code_span_paths(content: str) -> list[str]:
    """The archive paths the index's TABLE renders as code spans.

    Scoped to the table rows: the index's prose also names archive paths
    in code spans (the note that lists which documents are tracked), and
    those are not the rendering under test.
    """
    paths: list[str] = []
    for line in content.splitlines():
        if not line.startswith("|"):
            continue
        paths.extend(re.findall(r"`([^`]*\.archive/[^`]*)`", line))
    return paths


def test_an_untracked_document_renders_its_path_as_a_code_span() -> None:
    """An untracked document must not become a link a clone cannot resolve.

    The path is still shown, so the reader can find the document on a
    machine that holds the archive -- but it is not a link, so the gate's
    link check has nothing to resolve and a fresh clone passes.
    """
    content = archive_index.render([_row(tracked=False)])
    assert _archive_links(content) == []
    assert "plans/.archive/2026-10-04-example.md" in _code_span_paths(content)
    assert "Example plan" in content


def test_a_tracked_document_keeps_its_link() -> None:
    """A tracked document survives a clone, so its link is a real one.

    This is the exception the archive policy already allows: a document
    that slipped through the policy is tracked, and its link resolves on
    every clone.
    """
    content = archive_index.render([_row(tracked=True)])
    assert _archive_links(content) == ["plans/.archive/2026-10-04-example.md"]
    assert "plans/.archive/2026-10-04-example.md" not in _code_span_paths(content)


def test_the_rendered_index_emits_no_unresolvable_link() -> None:
    """No rendered link may point into an archive path that git ignores.

    This is the property that was broken, stated over the whole rendered
    index: every link it emits into an archive directory is one a clone
    can resolve. A renderer that regressed to linking every row would
    fail here even though each individual row looked right.
    """
    rows = [
        _row(tracked=True, link="plans/.archive/2026-10-04-tracked.md"),
        _row(tracked=False, link="plans/.archive/2026-10-04-untracked.md"),
    ]
    content = archive_index.render(rows)
    assert _archive_links(content) == ["plans/.archive/2026-10-04-tracked.md"]
    assert set(_code_span_paths(content)) == {
        "plans/.archive/2026-10-04-untracked.md",
    }


def test_a_rendered_index_survives_the_formatter() -> None:
    """The rendered index is still a formatter fixed point.

    The generator runs the formatter over its own output (see
    :func:`canonical`), and the pre-commit hook runs it again over the
    file. If the two disagreed, the hook would rewrite the file on every
    commit and ``--check`` -- which compares bytes -- could never be
    green. A code span is new content in the table cell, so this property
    is asserted again here rather than assumed.
    """
    pytest.importorskip("mdformat")
    content = archive_index.canonical(archive_index.render([_row(tracked=False)]))
    assert archive_index.canonical(content) == content
