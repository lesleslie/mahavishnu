"""The archive index and the formatter that also writes it.

**Why this exists.** ``docs/archive-index.md`` has two writers: the
generator that writes it (``scripts/regenerate_archive_index.py``), and
the repository's pre-commit hook, which runs ``mdformat`` over every
markdown file. The hook runs *after* the generator, so the formatter's
spelling is the one that survives -- and ``--check`` compares bytes, so
a generator whose spelling the formatter rewrites can never be green.

These tests hold the two to the same output.

**Why a fixture corpus.** The archive is gitignored, so a clean
checkout holds none of it and no machine-independent test can assert
anything about the live corpus. The fixture carries the characters that
make the formatter's escaping non-trivial -- an underscore and an
asterisk in a title -- so the escaping path is exercised without the
test depending on a machine's local archive.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

from scripts import regenerate_archive_index as archive_index

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "regenerate_archive_index.py"
TRACKED_INDEX = REPO_ROOT / "docs" / "archive-index.md"


def _row(**overrides: Any) -> dict[str, Any]:
    """One archived document, as :func:`collect` returns it."""
    row: dict[str, Any] = {
        "archive": "plans/.archive",
        "lifecycle": "plans-archive-policy",
        "path": "docs/plans/.archive/2026-10-04-example.md",
        "link": "plans/.archive/2026-10-04-example.md",
        "title": "Delete _lifespan_with_dhara_cleanup and promote *-mcp servers",
        "status": "shipped",
        "role": "implementation",
        "kind": "plan",
        "date": "2026-10-04",
        "topic": "example",
        "superseded_by": "",
    }
    row.update(overrides)
    return row


def test_the_tracked_index_is_a_formatter_fixed_point() -> None:
    """The tracked file is what the formatter would write.

    If it is not, the hook rewrites it on the next commit and the
    generator's ``--check`` fails: the two writers are then arguing over
    the same bytes.
    """
    pytest.importorskip("mdformat")
    tracked = TRACKED_INDEX.read_text(encoding="utf-8")
    assert archive_index.canonical(tracked) == tracked


def test_the_written_index_is_a_formatter_fixed_point(tmp_path: Path) -> None:
    """What the generator writes survives the formatter unchanged.

    This is the property that was broken. The generator emitted
    ``superseded_by: null`` and unescaped underscores and asterisks,
    the formatter rewrote all three, and ``--check`` -- which compares
    bytes -- could therefore never be green.

    The assertion is on the *script's product*, not on a value the
    test canonicalised itself: a generator that stopped formatting its
    own output would write bytes the hook rewrites, and this fails.
    """
    pytest.importorskip("mdformat")
    out = tmp_path / "archive-index.md"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--out", str(out)],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    written = out.read_text(encoding="utf-8")
    assert archive_index.canonical(written) == written


def test_the_generated_index_is_a_formatter_fixed_point() -> None:
    """The rendered index survives the formatter unchanged.

    The same property as the test above, stated on the rendering
    itself so that a change to the renderer is caught even when the
    script is not run.
    """
    pytest.importorskip("mdformat")
    content = archive_index.canonical(archive_index.render([_row()]))
    assert archive_index.canonical(content) == content


def test_the_generated_index_carries_the_formatter_escaping() -> None:
    """The formatter's escaping is in the bytes, not merely implied.

    The underscore and the asterisk come from an archived plan's own
    title, so the generator cannot avoid them; it can only make sure
    the formatter's spelling of them is what lands on disk.
    """
    pytest.importorskip("mdformat")
    content = archive_index.canonical(archive_index.render([_row()]))
    assert "\\_lifespan_with_dhara_cleanup" in content
    assert "\\*-mcp" in content
    assert "superseded_by: null" not in content
    assert "superseded_by:\n" in content


def test_an_empty_corpus_cannot_replace_a_populated_index() -> None:
    """A machine with no archive must not wipe the record of one.

    The archive is gitignored, so the tracked index is a record of an
    archive that lives on other machines. Replacing it with an empty
    index would turn that record into a claim that there is no archive.
    """
    populated = "# Archive Index\n\n421 archived documents.\n"
    assert archive_index.empty_corpus_blocks_write([], populated)
    assert not archive_index.empty_corpus_blocks_write([], "")
    assert not archive_index.empty_corpus_blocks_write([_row()], populated)
