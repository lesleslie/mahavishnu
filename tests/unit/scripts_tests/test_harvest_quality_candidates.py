"""Tests for scripts/harvest-quality-candidates.py — the candidate harvester.

The harvester gathers documents for the content-quality corpus and
leaves the labels to a human, so what it has to get right is the
mechanical part: a record's identity, the truncation the dataset spec
asks for, the code it detects, and the empty label slots.
"""

from __future__ import annotations

import csv
import importlib.util
import io
from pathlib import Path
from types import ModuleType

import pytest

from mahavishnu.ingesters.code_precision import extract_code_blocks

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "harvest-quality-candidates.py"

pytestmark = pytest.mark.unit


def _load_harvester() -> ModuleType:
    """Load the hyphenated script by path."""
    spec = importlib.util.spec_from_file_location(
        "harvest_quality_candidates", SCRIPT_PATH
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HARVESTER = _load_harvester()

#: A document with one fenced Python block, long enough to be truncated.
DOCUMENT = (
    "# Cache\n\n"
    "The cache provides a key for every rendered page. The lookup "
    "returns a stored entry when the map holds one. The eviction "
    "policy drops the oldest entry once the map exceeds its capacity "
    "limit.\n\n"
    "```python\n"
    "def lookup(cache, key):\n"
    "    return cache.get(key)\n"
    "```\n\n" + ("The policy keeps the map bounded. " * 900)
)


class TestTheCandidateRecord:
    """The mechanical fields of a candidate."""

    def test_the_id_is_derived_from_the_url(self):
        """The dataset spec's ``source-{hash}`` form, and it is stable."""
        first = HARVESTER.candidate_id("https://example.com/a")
        second = HARVESTER.candidate_id("https://example.com/a")

        assert first == second
        assert first.startswith("source-")
        assert first != HARVESTER.candidate_id("https://example.com/b")

    def test_the_content_is_truncated_to_the_spec_limit(self):
        """The spec allows the stored content to be truncated at 10,000."""
        candidate = HARVESTER.build_candidate(
            url="https://example.com/a",
            source_type="webpage",
            tags=["python"],
            title="Cache",
            content=DOCUMENT,
        )

        assert len(candidate["content"]) == HARVESTER.CONTENT_LIMIT
        assert candidate["content"].startswith("# Cache")

    def test_content_length_records_the_full_extracted_length(self):
        """The length of the original, before the truncation."""
        candidate = HARVESTER.build_candidate(
            url="https://example.com/a",
            source_type="webpage",
            tags=["python"],
            title="Cache",
            content=DOCUMENT,
        )

        assert candidate["content_length"] == len(DOCUMENT)
        assert candidate["content_length"] > len(candidate["content"])

    def test_the_word_count_counts_the_stored_content(self):
        """The count is of what is stored, not of what was truncated."""
        candidate = HARVESTER.build_candidate(
            url="https://example.com/a",
            source_type="webpage",
            tags=["python"],
            title="Cache",
            content=DOCUMENT,
        )

        assert candidate["word_count"] == len(candidate["content"].split())

    def test_code_blocks_are_detected_with_the_shipped_extractor(self):
        """The harvester uses the same extractor the scorer measures with."""
        candidate = HARVESTER.build_candidate(
            url="https://example.com/a",
            source_type="webpage",
            tags=["python"],
            title="Cache",
            content=DOCUMENT,
        )

        assert candidate["has_code"] is True
        assert candidate["code_languages"] == ["python"]

    def test_a_document_without_code_is_marked_as_such(self):
        """A prose document carries no code fields."""
        candidate = HARVESTER.build_candidate(
            url="https://example.com/a",
            source_type="webpage",
            tags=["prose"],
            title="Prose",
            content="Just prose. No code here at all.",
        )

        assert candidate["has_code"] is False
        assert candidate["code_languages"] == []

    def test_the_domain_is_the_host_without_its_www_prefix(self):
        """The domain field is the site, not the prefix."""
        candidate = HARVESTER.build_candidate(
            url="https://www.example.com/a",
            source_type="webpage",
            tags=[],
            title="A",
            content="text",
        )

        assert candidate["domain"] == "example.com"

    def test_the_label_slots_are_empty(self):
        """A candidate carries no label — a human writes those."""
        candidate = HARVESTER.build_candidate(
            url="https://example.com/a",
            source_type="webpage",
            tags=["python"],
            title="Cache",
            content=DOCUMENT,
        )

        assert candidate["label"] is None
        assert candidate["scores"] == {}
        assert candidate["annotator"] is None
        assert candidate["annotated_at"] is None
        assert candidate["notes"] == ""


class TestTheLabelsTemplate:
    """The CSV the annotator fills the labels into."""

    def test_it_carries_one_row_per_candidate_keyed_by_id(self):
        """A spreadsheet is the right shape for forty rows of numbers."""
        candidates = [
            HARVESTER.build_candidate(
                url="https://example.com/a",
                source_type="webpage",
                tags=["python"],
                title="Cache",
                content=DOCUMENT,
            ),
            HARVESTER.build_candidate(
                url="https://example.com/b",
                source_type="blog",
                tags=[],
                title="Other",
                content="prose",
            ),
        ]

        rows = list(csv.reader(io.StringIO(HARVESTER.labels_template(candidates))))

        header, first, second = rows[0], rows[1], rows[2]
        assert header[:2] == ["id", "source"]
        assert "readability" in header
        assert "relevance" in header
        assert first[0] == candidates[0]["id"]
        assert second[0] == candidates[1]["id"]

    def test_the_label_columns_start_empty(self):
        """Nothing is pre-filled — a label is a human's to write."""
        candidates = [
            HARVESTER.build_candidate(
                url="https://example.com/a",
                source_type="webpage",
                tags=[],
                title="Cache",
                content=DOCUMENT,
            )
        ]

        rows = list(csv.reader(io.StringIO(HARVESTER.labels_template(candidates))))

        assert rows[1][2:] == [""] * (len(rows[0]) - 2)


class TestTheWorksheet:
    """The worksheet the human labelling pass reads."""

    def test_it_lists_every_candidate_with_its_url(self):
        """Each candidate is identified by the URL it came from."""
        candidates = [
            HARVESTER.build_candidate(
                url="https://example.com/a",
                source_type="webpage",
                tags=["python"],
                title="Cache",
                content=DOCUMENT,
            ),
            HARVESTER.build_candidate(
                url="https://example.com/b",
                source_type="blog",
                tags=[],
                title="Other",
                content="prose",
            ),
        ]

        text = HARVESTER.worksheet(candidates)

        assert "https://example.com/a" in text
        assert "https://example.com/b" in text

    def test_it_shows_the_content_and_the_empty_label_slots(self):
        """The annotator judges the extracted text, and fills a table."""
        candidates = [
            HARVESTER.build_candidate(
                url="https://example.com/a",
                source_type="webpage",
                tags=["python"],
                title="Cache",
                content=DOCUMENT,
            )
        ]

        text = HARVESTER.worksheet(candidates)

        assert "def lookup(cache, key):" in text
        assert "readability" in text
        assert "relevance" in text


class TestTheMarkdownConversion:
    """The harvested text keeps its code, and says what language it is.

    The corpus's existing samples carry fenced code with a language on
    the fence, and the technical-precision metric needs exactly that:
    a block whose language is unknown cannot be parsed, and a block
    that is parsed as the wrong language reports errors that are not
    there.
    """

    HTML = """
    <html><head><title>Cache</title></head><body><main>
    <h1>Cache</h1>
    <p>The cache provides a key for every rendered page.</p>
    <div class="highlight-python3 notranslate"><div class="highlight">
    <pre><code>key = "a"
value = key</code></pre></div></div>
    <ul><li>first</li><li>second</li></ul>
    </main></body></html>
    """

    def test_the_title_comes_from_the_page(self):
        """The title tag names the document."""
        title, _ = HARVESTER.extract_document(self.HTML, "https://example.com/a")

        assert title == "Cache"

    def test_the_headings_become_markdown_headings(self):
        """The corpus's samples are markdown, not plain text."""
        _, content = HARVESTER.extract_document(self.HTML, "https://example.com/a")

        assert "# Cache" in content

    def test_a_code_block_keeps_its_language(self):
        """The language is read from the classes around the block."""
        _, content = HARVESTER.extract_document(self.HTML, "https://example.com/a")

        assert "```python3" in content
        assert 'key = "a"' in content

    def test_a_list_becomes_a_list(self):
        """The structure of the document is part of what is judged."""
        _, content = HARVESTER.extract_document(self.HTML, "https://example.com/a")

        assert "- first" in content
        assert "- second" in content

    def test_the_harvested_code_is_measurable(self):
        """The extracted blocks are the ones the metric can parse."""
        _, content = HARVESTER.extract_document(self.HTML, "https://example.com/a")

        blocks = extract_code_blocks(content)
        assert [block.language for block in blocks] == ["python3"]
