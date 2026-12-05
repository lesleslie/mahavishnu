"""Tests for scripts/harvest-quality-candidates.py — the candidate harvester.

The harvester gathers documents for the content-quality corpus and
leaves the labels to a human, so what it has to get right is the
mechanical part: a record's identity, the truncation the dataset spec
asks for, the code it detects, and the empty label slots.
"""

from __future__ import annotations

import csv
import importlib.util
import inspect
import io
from pathlib import Path
from types import ModuleType

import pytest

import httpx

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

    def test_the_truncation_does_not_leave_a_code_block_open(self):
        """A document cut inside a code block keeps its markdown balanced.

        The spec allows the stored content to be truncated, and a
        truncation that lands inside a code block leaves the document
        unbalanced: the reader sees prose where the code was, and the
        extractor reads the rest of the document as code.
        """
        content = (
            "# Doc\n\n```python\na = 1\n```\n\n```python\n" + ("b = 2\n" * 3000) + "```\n"
        )
        candidate = HARVESTER.build_candidate(
            url="https://example.com/a",
            source_type="webpage",
            tags=[],
            title="Doc",
            content=content,
        )

        assert len(candidate["content"]) <= HARVESTER.CONTENT_LIMIT
        assert candidate["content"].count("```") == 2
        assert candidate["content"].endswith("```")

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


class TestTheLabelsTemplateIsNotOverwritten:
    """A filled template is a labelling pass, not a scratch file.

    The harvester writes the template on every run, and the template is
    where the annotator's scores live. Refreshing the worksheet must
    not wipe them.
    """

    HEADER = "id,source,label,readability,depth,completeness,accuracy,relevance,notes\n"

    def test_a_fresh_template_is_written(self, tmp_path: Path):
        """Nothing is in the way, so the template is written."""
        labels = tmp_path / "labels.csv"
        labels.write_text(
            self.HEADER + "source-abc,https://example.com/a,,,,,,,\n",
            encoding="utf-8",
        )

        written = HARVESTER.write_labels_template(labels, "id,source\n")

        assert written is True
        assert labels.read_text(encoding="utf-8") == "id,source\n"

    def test_a_template_carrying_labels_is_left_alone(self, tmp_path: Path):
        """A labelling pass survives a re-run of the harvester."""
        labels = tmp_path / "labels.csv"
        original = (
            self.HEADER + "source-abc,https://example.com/a,good,5,5,5,5,5,work\n"
        )
        labels.write_text(original, encoding="utf-8")

        written = HARVESTER.write_labels_template(labels, "id,source\n")

        assert written is False
        assert labels.read_text(encoding="utf-8") == original

    def test_a_partly_filled_template_is_left_alone(self, tmp_path: Path):
        """A labelling pass in progress is still a labelling pass."""
        labels = tmp_path / "labels.csv"
        original = self.HEADER + "source-abc,https://example.com/a,good,,,,,,,\n"
        labels.write_text(original, encoding="utf-8")

        written = HARVESTER.write_labels_template(labels, "id,source\n")

        assert written is False
        assert labels.read_text(encoding="utf-8") == original

    def test_a_note_alone_is_an_annotators_work(self, tmp_path: Path):
        """The note is the annotator's, even with no scores beside it."""
        labels = tmp_path / "labels.csv"
        original = self.HEADER + "source-abc,https://example.com/a,,,,,,,a note\n"
        labels.write_text(original, encoding="utf-8")

        written = HARVESTER.write_labels_template(labels, "id,source\n")

        assert written is False
        assert labels.read_text(encoding="utf-8") == original


class TestTheTagsAreNotDuplicated:
    """A tag the seed already carries is not appended again.

    The seed that expects a 404 already names the error page in its
    own tags, and the harvester says so a second time. A dataset
    field that lists the same tag twice reads as two facts to
    whoever counts them.
    """

    def test_a_seed_naming_the_tag_keeps_it_once(self):
        seed = {
            "url": "https://example.com/a",
            "source_type": "webpage",
            "tags": ["edge-case", "error-page"],
            "expect_status": 404,
        }

        assert HARVESTER.tags_for_seed(seed).count("error-page") == 1

    def test_a_seed_that_does_not_name_it_gets_it(self):
        """The tag is the harvester's to add when the seed is silent."""
        seed = {
            "url": "https://example.com/a",
            "source_type": "webpage",
            "tags": ["edge-case"],
            "expect_status": 404,
        }

        assert HARVESTER.tags_for_seed(seed) == ["edge-case", "error-page"]

    def test_a_normal_seed_keeps_its_tags(self):
        seed = {
            "url": "https://example.com/a",
            "source_type": "webpage",
            "tags": ["documentation"],
        }

        assert HARVESTER.tags_for_seed(seed) == ["documentation"]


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


class _FakeResponse:
    """One canned HTTP response."""

    def __init__(self, status_code: int, text: str = "", location: str = "") -> None:
        self.status_code = status_code
        self.text = text
        self.headers = {"location": location} if location else {}


class _FakeClient:
    """An HTTP client that answers from a table."""

    def __init__(self, responses: dict[str, object]) -> None:
        self._responses = responses
        self.requested: list[str] = []
        self.sent: list[dict[str, object]] = []

    def get(self, url: str, **kwargs: object) -> object:
        self.requested.append(url)
        self.sent.append(
            {
                "url": url,
                "headers": dict(kwargs.get("headers") or {}),
                "extensions": dict(kwargs.get("extensions") or {}),
            }
        )
        answer = self._responses.get(url)
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            return _FakeResponse(404)
        return answer

    def close(self) -> None:
        """Nothing to close."""


class TestTheFetchIsBounded:
    """What the harvester will fetch, and what it refuses to fetch.

    The seed list is a file in the repo, but a page is not: it decides
    where its own redirects go. So every hop is checked again -- the
    address it resolves to, and the robots.txt of the host it lands on
    -- rather than the first URL being trusted for the whole chain.
    """

    def test_the_loopback_and_private_ranges_are_not_public(self):
        """A page cannot point the harvester at the machine's own network."""
        for address in (
            "127.0.0.1",
            "169.254.169.254",
            "10.0.0.1",
            "192.168.1.1",
            "172.16.0.1",
            "::1",
        ):
            assert HARVESTER.is_public_address(address) is False

    def test_the_shared_address_range_is_not_public(self):
        """100.64.0.0/10 is carrier-grade NAT, and it is not public.

        The older checks read "private" as the private ranges and
        missed the shared one, which routes inside a provider's
        network just as well as 10/8 does.
        """
        assert HARVESTER.is_public_address("100.64.0.1") is False
        assert HARVESTER.is_public_address("100.127.255.254") is False

    def test_a_multicast_address_is_not_public(self):
        """Multicast is global by the registry's own answer."""
        assert HARVESTER.is_public_address("224.0.0.1") is False

    def test_a_public_address_is_public(self):
        assert HARVESTER.is_public_address("93.184.216.34") is True

    def test_a_url_that_is_not_http_is_refused(self):
        """Only the two schemes a document is served over."""
        assert HARVESTER.is_public_url("file:///etc/passwd") is False
        assert HARVESTER.is_public_url("ftp://example.com/a") is False

    def test_a_redirect_to_a_private_address_is_refused(self):
        """The redirect is checked, not the URL that started it."""
        client = _FakeClient(
            {
                "http://93.184.216.34/a": _FakeResponse(
                    302, location="http://127.0.0.1/secret"
                ),
            }
        )
        fetcher = HARVESTER.Fetcher(
            {"93.184.216.34", "127.0.0.1"},
            delay=0.0,
            client=client,
        )

        assert fetcher.fetch("http://93.184.216.34/a") is None
        assert "http://127.0.0.1/secret" not in client.requested

    def test_a_redirect_is_checked_against_the_new_host_s_robots(self):
        """The hop's own host decides, not the host the chain started on.

        The second host here is a public one, so it is the robots.txt
        and not the address check that stops the fetch.
        """
        client = _FakeClient(
            {
                "http://93.184.216.34/a": _FakeResponse(
                    302, location="http://8.8.8.8/b"
                ),
                "https://8.8.8.8/robots.txt": _FakeResponse(
                    200, text="User-agent: *\nDisallow: /\n"
                ),
            }
        )
        fetcher = HARVESTER.Fetcher(
            {"93.184.216.34", "8.8.8.8"},
            delay=0.0,
            client=client,
        )

        assert fetcher.fetch("http://93.184.216.34/a") is None
        assert "http://8.8.8.8/b" not in client.requested

    def test_a_robots_txt_that_cannot_be_read_blocks_the_fetch(self):
        """An unreadable policy is not permission.

        A harvester that treats "I could not read the rules" as "there
        are no rules" fetches whatever it is told to.
        """
        client = _FakeClient(
            {
                "https://93.184.216.34/robots.txt": httpx.ConnectError("unreachable"),
            }
        )
        fetcher = HARVESTER.Fetcher(
            {"93.184.216.34"},
            delay=0.0,
            client=client,
        )

        assert fetcher.fetch("http://93.184.216.34/a") is None
        assert "http://93.184.216.34/a" not in client.requested

    def test_a_host_with_no_robots_txt_is_fetched(self):
        """A host that publishes no rules is not a host that blocks."""
        client = _FakeClient(
            {
                "https://93.184.216.34/robots.txt": _FakeResponse(404),
                "http://93.184.216.34/a": _FakeResponse(
                    200, text="<html><body><main><p>Hello there.</p></main></body></html>"
                ),
            }
        )
        fetcher = HARVESTER.Fetcher(
            {"93.184.216.34"},
            delay=0.0,
            client=client,
        )

        fetched = fetcher.fetch("http://93.184.216.34/a")

        assert fetched is not None
        assert "Hello there." in fetched[1]

    def test_a_redirect_chain_longer_than_the_limit_is_refused(self):
        """A chain that never ends is not followed."""
        responses = {}
        current = "http://93.184.216.34/0"
        for hop in range(10):
            nxt = f"http://93.184.216.34/{hop + 1}"
            responses[current] = _FakeResponse(302, location=nxt)
            current = nxt
        client = _FakeClient(responses)
        fetcher = HARVESTER.Fetcher(
            {"93.184.216.34"},
            delay=0.0,
            client=client,
        )

        assert fetcher.fetch("http://93.184.216.34/0") is None


class TestTheConnectionIsPinnedToTheValidatedAddress:
    """The address that is dialled is the address that was checked.

    A name is looked up once and the connection is made to the address
    that came back. A name that answers one way when it is checked and
    another way when it is connected to -- the rebinding attack -- has
    no window to act in, because the second lookup never happens.
    """
    def _client(self) -> _FakeClient:
        return _FakeClient(
            {
                "https://93.184.216.34/robots.txt": _FakeResponse(404),
                "http://93.184.216.34/a": _FakeResponse(
                    200, text="<html><body><main><p>Hello there.</p></main></body></html>"
                ),
            }
        )

    def test_the_request_goes_to_the_address_that_was_validated(self):
        """The connection is made to the resolved address."""
        client = self._client()
        fetcher = HARVESTER.Fetcher(
            {"docs.example"},
            delay=0.0,
            client=client,
            resolver=lambda host: ["93.184.216.34"],
        )

        fetched = fetcher.fetch("http://docs.example/a")

        assert fetched is not None
        assert "http://93.184.216.34/a" in client.requested
        assert "http://docs.example/a" not in client.requested

    def test_the_name_is_kept_in_the_host_header_and_the_handshake(self):
        """The server still sees the host it expects.

        The certificate is checked against the name, not the address,
        so pinning the connection does not weaken the TLS check.
        """
        client = self._client()
        fetcher = HARVESTER.Fetcher(
            {"docs.example"},
            delay=0.0,
            client=client,
            resolver=lambda host: ["93.184.216.34"],
        )

        fetcher.fetch("http://docs.example/a")

        sent = [entry for entry in client.sent if entry["url"].endswith("/a")]
        assert sent
        assert sent[0]["headers"].get("Host") == "docs.example"
        assert sent[0]["extensions"].get("sni_hostname") == "docs.example"

    def test_a_name_that_resolves_to_a_private_address_is_refused(self):
        """The address dialled is validated in the same breath."""
        client = self._client()
        fetcher = HARVESTER.Fetcher(
            {"docs.example"},
            delay=0.0,
            client=client,
            resolver=lambda host: [],
        )

        assert fetcher.fetch("http://docs.example/a") is None
        assert "http://93.184.216.34/a" not in client.requested


class TestOnlyTheHostsTheSeedListNamesAreFetched:
    """The harvester fetches the hosts the seeds name, and no others.

    A page decides where its own redirects go. A public address is not
    enough: the question a redirect raises is "is this the document
    the seed meant", and the seed list is what answers it.
    """

    def test_a_redirect_to_a_host_outside_the_set_is_refused(self):
        """The landing host has to be one the seeds name."""
        client = _FakeClient(
            {
                "http://93.184.216.34/a": _FakeResponse(
                    302, location="http://8.8.8.8/b"
                ),
                "https://8.8.8.8/robots.txt": _FakeResponse(404),
            }
        )
        fetcher = HARVESTER.Fetcher(
            delay=0.0,
            client=client,
            allowed_hosts={"93.184.216.34"},
        )

        assert fetcher.fetch("http://93.184.216.34/a") is None
        assert "http://8.8.8.8/b" not in client.requested

    def test_a_redirect_within_the_set_is_followed(self):
        """The set is about the hosts, not about refusing to redirect."""
        client = _FakeClient(
            {
                "https://93.184.216.34/robots.txt": _FakeResponse(404),
                "http://93.184.216.34/a": _FakeResponse(
                    302, location="http://93.184.216.34/b"
                ),
                "http://93.184.216.34/b": _FakeResponse(
                    200,
                    text="<html><body><main><p>Hello there.</p></main></body></html>",
                ),
            }
        )
        fetcher = HARVESTER.Fetcher(
            {"93.184.216.34"},
            delay=0.0,
            client=client,
        )

        fetched = fetcher.fetch("http://93.184.216.34/a")

        assert fetched is not None
        assert "Hello there." in fetched[1]

    def test_the_host_set_is_not_optional(self):
        """A control that can be left out is one call away from being off.

        The host set is a fetcher's first argument and it has no
        default, so there is no way to build a fetcher that could
        fetch anything.
        """
        parameters = inspect.signature(HARVESTER.Fetcher.__init__).parameters

        assert parameters["allowed_hosts"].default is inspect.Parameter.empty


class TestTheFenceCannotBeEscaped:
    """A page's own text cannot break out of the fence around it.

    The harvested text is markdown, and the worksheet wraps a document
    in a fence so the annotator reads the text and not the structure.
    A document that contains a fence would end it early, and the rest
    of the document would be read as instructions rather than as text
    to be judged.
    """

    HTML = (
        '<html><head><title>Cache</title></head><body><main>'
        '<pre><code class="language-python">x = """\n```\ny = 2\n"""\n</code></pre>'
        "</main></body></html>"
    )

    def test_a_code_block_containing_backticks_keeps_its_own_fence(self):
        """The fence is longer than the longest run inside the body."""
        _, content = HARVESTER.extract_document(self.HTML, "https://example.com/a")

        assert "````" in content
        assert content.count("````") == 2

    def test_the_harvested_block_is_still_one_block(self):
        """The extractor sees one block, not two."""
        _, content = HARVESTER.extract_document(self.HTML, "https://example.com/a")

        blocks = extract_code_blocks(content)

        assert len(blocks) == 1
        assert blocks[0].language == "python"

    def test_the_worksheet_fence_survives_content_containing_backticks(self):
        """The worksheet's fence is as long as it needs to be."""
        candidate = HARVESTER.build_candidate(
            url="https://example.com/a",
            source_type="webpage",
            tags=[],
            title="Cache",
            content="Before\n\n```\nnot a fence\n```\n\nAfter",
        )

        text = HARVESTER.worksheet([candidate])

        assert "````" in text
        assert text.count("````") == 2

    def test_a_title_carrying_a_newline_stays_on_one_line(self):
        """A page's title is one line of text, not two headings."""
        candidate = HARVESTER.build_candidate(
            url="https://example.com/a",
            source_type="webpage",
            tags=[],
            title="Cache\n\n## Injected heading",
            content="text",
        )

        text = HARVESTER.worksheet([candidate])

        assert "## 1. Cache ## Injected heading" in text
        assert "\n## Injected heading" not in text


class TestThePagesOwnMarkupCannotReachTheWorksheet:
    """A page's own text cannot put markup into the worksheet.

    The worksheet is a Markdown document that a person opens in a
    renderer. A page controls its title and declares its own code
    languages, so raw interpolation would let a page put HTML in the
    document — which is script in any permissive renderer — or Markdown
    metacharacters in a position that changes the structure around it.
    """

    def test_a_title_carrying_html_is_escaped(self):
        candidate = HARVESTER.build_candidate(
            url="https://example.com/a",
            source_type="webpage",
            tags=[],
            title='<img src=x onerror="alert(1)">',
            content="text",
        )

        text = HARVESTER.worksheet([candidate])

        assert "<img" not in text
        assert "&lt;img" in text

    def test_a_title_carrying_markdown_metacharacters_is_escaped(self):
        candidate = HARVESTER.build_candidate(
            url="https://example.com/a",
            source_type="webpage",
            tags=[],
            title="Cache * **bold** `code` [link](x)",
            content="text",
        )

        text = HARVESTER.worksheet([candidate])

        assert r"Cache \* \*\*bold\*\* \`code\` \[link\]" in text

    def test_a_declared_code_language_is_validated(self):
        """A fence's language token comes from the page, so it is checked."""
        candidate = HARVESTER.build_candidate(
            url="https://example.com/a",
            source_type="webpage",
            tags=[],
            title="Cache",
            content="```<script>\nalert(1)\n```",
        )

        text = HARVESTER.worksheet([candidate])

        # The label is validated; the page's own text stays inside the
        # fence, where it renders as the literal characters it is.
        assert "- **Code**: yes — other" in text
        assert "<script>" not in text.split("````text")[0]

    def test_a_tag_carrying_html_is_escaped(self):
        """Tags come from the seed list today; the escape is defence in depth."""
        candidate = HARVESTER.build_candidate(
            url="https://example.com/a",
            source_type="webpage",
            tags=["<b>bold</b>"],
            title="Cache",
            content="text",
        )

        text = HARVESTER.worksheet([candidate])

        assert "<b>bold</b>" not in text
        assert "&lt;b&gt;bold" in text

    def test_ordinary_text_is_unchanged(self):
        """The escape must not mangle a normal title."""
        candidate = HARVESTER.build_candidate(
            url="https://example.com/a",
            source_type="webpage",
            tags=["reference"],
            title="Cache — a normal title",
            content="text",
        )

        text = HARVESTER.worksheet([candidate])

        assert "## 1. Cache — a normal title" in text
        assert "- **Tags**: reference" in text
