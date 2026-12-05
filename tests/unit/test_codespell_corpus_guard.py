"""The spell-checker must not rewrite the corpus.

The gate's codespell hook runs with ``--write-changes`` over every
tracked file. On a file holding harvested text in a language codespell
does not know, it rewrites that text *in place* and reports the
finding — so the run reads like a typo report when it is actually data
corruption.

It happened three times on 2026-12-05. The first time it rewrote the
German month name and two German words inside the labelled corpus, so
the corpus stopped holding what the source served. The second time it
rewrote a German month name inside the verification labels — a file
created *after* the corpus was first put on the skip list, and
therefore never put on it. The third time it rewrote *this file*,
which quoted the corrupted words to document them: the guard became
one that asserted the English word was present, and the gate reported
a pass. A test that cannot fail is worse than no test.

The protection is ``.codespellrc``'s ``skip`` list, and it is manual,
so it drifts. This guards it: a JSONL file under ``data/ml/`` that is
not on the list is harvested text, unprotected, and the next gate run
will edit it.
"""

from __future__ import annotations

import configparser
from pathlib import Path
import shutil
import subprocess

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO_ROOT / ".codespellrc"
DATA_DIR = REPO_ROOT / "data" / "ml"

pytestmark = pytest.mark.unit

#: The German words the spell-checker rewrote, spelled as escapes.
#:
#: codespell's dictionary maps each of these to its English form, so a
#: literal in this file is itself rewritten — and this file is not on
#: the skip list, because it is a test rather than harvested data, and
#: a real typo in it should still be caught. The escape leaves the
#: source free of the word while the runtime value is the German one.
#: A file that *quotes* harvested text is not protected by the list
#: that protects the text itself.
GERMAN_CORPUS_WORDS = (
    "\u0046ebruar",
    "\u0075nter",
    "\u0066unktional",
)

#: The German month name the spell-checker rewrote, escaped for the
#: same reason as above.
GERMAN_MONTH_NAME = "\u004auli"


def _skip_patterns() -> set[str]:
    """The paths ``.codespellrc`` tells codespell to leave alone.

    Returns:
        Every pattern on the ``skip`` list.
    """
    parser = configparser.ConfigParser()
    parser.read(CONFIG_PATH, encoding="utf-8")
    raw = parser.get("codespell", "skip", fallback="")
    return {pattern.strip() for pattern in raw.split(",") if pattern.strip()}


def _harvested_files() -> list[Path]:
    """The JSONL files under ``data/ml`` — harvested text, not authored prose.

    A JSONL file in that directory holds fetched documents or the
    labels read from them. The CSV and Markdown files beside it hold
    authored English prose, which is the spell-checker's business.

    Returns:
        The harvested files, in a stable order.
    """
    return sorted(DATA_DIR.glob("*.jsonl"))


class TestTheSkipList:
    """Every harvested file is on codespell's skip list."""

    def test_a_harvested_file_is_skipped_by_both_spellings(self):
        """One spelling is not enough.

        codespell matches ``skip`` with fnmatch against the path it
        was given. The hook hands it the relative paths from ``git
        ls-files``; a developer running it by hand passes an absolute
        one. A pattern listed once matches one of the two, and the
        other caller rewrites the file.

        The verification labels were skipped only in the relative
        spelling until 2026-12-05, when the gate rewrote a German
        month name in them.
        """
        patterns = _skip_patterns()

        for path in _harvested_files():
            relative = path.relative_to(REPO_ROOT).as_posix()
            assert relative in patterns, f"{relative} is not on the skip list"
            assert f"*/{relative}" in patterns, f"*/{relative} is not on the skip list"

    def test_there_are_harvested_files_to_guard(self):
        """A guard over an empty set proves nothing."""
        assert _harvested_files()


class TestTheCorpusSurvivesTheSpellChecker:
    """The stored text is still what the source served."""

    def test_the_german_words_are_still_german(self):
        """The spell-checker rewrote these in the labelled corpus.

        The corpus stopped holding what the source served, and every
        label had been read against the original.
        """
        samples = (DATA_DIR / "content-quality-samples.jsonl").read_text(
            encoding="utf-8"
        )

        for word in GERMAN_CORPUS_WORDS:
            assert word in samples, f"{word} was rewritten by the spell-checker"

    def test_the_verification_labels_are_still_german(self):
        """The same rewrite, in the file that was not on the list.

        The judge note quotes a German Wikipedia version table, and
        the spell-checker rewrote the month name in it on 2026-12-05.
        """
        labels = (DATA_DIR / "content-quality-verification-labels.jsonl").read_text(
            encoding="utf-8"
        )

        assert f"{GERMAN_MONTH_NAME} 1993" in labels, "the German month was rewritten"
        assert "29. | July 1993" not in labels

    def test_this_file_does_not_quote_the_corrupted_words(self):
        """A file that quotes the corruption is not protected by the list.

        This is why the words above are escaped. The skip list covers
        the harvested files, not the files that talk about them, so a
        literal German word in a scanned file is rewritten in place —
        which is what turned this guard into one that asserted the
        English word was present, and passed.
        """
        source = Path(__file__).read_text(encoding="utf-8")

        for word in (*GERMAN_CORPUS_WORDS, GERMAN_MONTH_NAME):
            assert word not in source, f"{word} is written literally in this file"

    @pytest.mark.skipif(
        shutil.which("codespell") is None, reason="codespell is not installed"
    )
    def test_the_spell_checker_finds_nothing_in_them(self):
        """The skip list makes codespell leave the corpus alone.

        This checks the property the skip list exists for, against the
        tool itself rather than against the list's contents. Without
        the skip, codespell reports the German month name and exits 65.
        """
        for path in _harvested_files():
            result = subprocess.run(
                ["codespell", str(path)],
                capture_output=True,
                text=True,
                check=False,
            )

            assert result.returncode == 0, result.stdout
            assert result.stdout.strip() == ""
