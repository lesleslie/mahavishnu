#!/usr/bin/env python3
"""Harvest candidate documents for the content-quality corpus.

The labelled corpus is small — ten samples against the dataset spec's
v0.1 target of forty to fifty — and growing it is two jobs: gathering
the documents, and labelling them. This script does the first.

It follows the sampling strategy in
``docs/ml/CONTENT_QUALITY_DATASET_SPEC.md``: the seed list in
``data/ml/quality-candidate-seeds.json`` names the categories, and this
fetches one document per seed, extracts its text, and writes a
candidate record with the mechanical fields filled and the label fields
empty.

Nothing is labelled here. A candidate carries no score until a human
writes one, and the corpus file holds labelled samples only — so the
candidates land in their own file, and
``scripts/promote-quality-candidates.py`` moves the labelled ones into
the corpus.

Every fetch honours the host's ``robots.txt``, and the requests are
spaced so that a run reads like a reader rather than a crawler.

Usage:
    python scripts/harvest-quality-candidates.py
    python scripts/harvest-quality-candidates.py --worksheet
    python scripts/harvest-quality-candidates.py --delay 1.5
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
import csv
import hashlib
import html
import io
import ipaddress
import json
from pathlib import Path
import re
import socket
import time
from urllib.parse import urljoin, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import httpx

from mahavishnu.ingesters.code_precision import extract_code_blocks

REPO_ROOT = Path(__file__).resolve().parents[1]

#: A fence: a run of three or more backticks at the start of a line,
#: and whatever follows it on that line. CommonMark allows up to three
#: spaces of indentation before the run.
_FENCE_RUN = re.compile(r"(?m)^ {0,3}(`{3,})(.*)$")

DEFAULT_SEEDS = REPO_ROOT / "data" / "ml" / "quality-candidate-seeds.json"
DEFAULT_OUT = REPO_ROOT / "data" / "ml" / "content-quality-candidates.jsonl"
DEFAULT_WORKSHEET = REPO_ROOT / "data" / "ml" / "quality-labelling-worksheet.md"
DEFAULT_LABELS = REPO_ROOT / "data" / "ml" / "quality-labels-template.csv"

#: The dataset spec allows the stored content to be truncated "for
#: storage efficiency"; ten thousand characters is its figure.
CONTENT_LIMIT = 10_000

#: The rubric's dimensions, in the order the worksheet asks for them.
DIMENSIONS = ("readability", "depth", "completeness", "accuracy", "relevance")

USER_AGENT = (
    "mahavishnu-content-quality-harvester/1.0 "
    "(+https://github.com/lesleslie/mahavishnu; corpus research)"
)

#: The first two labels of a sub-domain name, for the handful of
#: non-English sources in the seed list.
_LANGUAGE_BY_SUBDOMAIN = {"de": "de", "ja": "ja", "fr": "fr", "es": "es"}

#: How many redirects the fetcher will follow. A page that redirects to
#: itself forever is not a document.
MAX_REDIRECTS = 5

#: The statuses that carry a redirect.
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


def is_public_address(address: str) -> bool:
    """Whether an IP address is a public one.

    ``is_global`` is the registry's own answer, and it covers the
    shared-address space (100.64.0.0/10) that the older checks read as
    public. Multicast is global by that answer and still is not
    somewhere a document is served from, so it is excluded here.

    Args:
        address: An IPv4 or IPv6 address.

    Returns:
        True when the address is routable on the public internet.
    """
    ip = ipaddress.ip_address(address)
    if ip.is_multicast or ip.is_loopback or ip.is_link_local:
        return False
    if ip.is_reserved or ip.is_unspecified:
        return False
    return ip.is_global


def resolve_public_addresses(host: str) -> list[str]:
    """The addresses a host resolves to, when every one of them is public.

    A name that resolves to a private address is not fetched, and a
    name that resolves to *some* private address is not fetched
    either: the address the connection lands on is the one that
    decides.

    Args:
        host: The host name.

    Returns:
        The public addresses, or an empty list when the host does not
        resolve or resolves to something that is not public.
    """
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError, UnicodeError:
        return []
    addresses = sorted({info[4][0] for info in infos})
    if not addresses:
        return []
    if not all(is_public_address(address) for address in addresses):
        return []
    return addresses


def public_addresses_for(
    url: str, resolver: Callable[[str], list[str]] = resolve_public_addresses
) -> list[str]:
    """The public addresses a URL's host resolves to.

    Args:
        url: The URL to check.
        resolver: How a host name is looked up. The fetcher passes its
            own, so that the address it dials is the one it checked.

    Returns:
        The addresses, or an empty list when the URL may not be
        fetched.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return []
    host = parsed.hostname or ""
    if not host:
        return []
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return resolver(host)
    return [host] if is_public_address(host) else []


def is_public_url(url: str) -> bool:
    """Whether a URL is one the harvester may fetch.

    Args:
        url: The URL to check.

    Returns:
        True when the URL is served over HTTP and its host resolves to
        a public address.
    """
    return bool(public_addresses_for(url))


def one_line(text: str) -> str:
    """A string as a single line of plain text.

    A page's title can carry a newline, a heading character or a control
    character, and the worksheet interpolates it into a heading — where
    a newline would start a new heading and a control character would
    be invisible. A title is one line of text.

    Args:
        text: The text to flatten.

    Returns:
        The text, with its line breaks collapsed and control
        characters dropped.
    """
    printable = "".join(
        character if character.isprintable() else " " for character in text
    )
    return " ".join(printable.split())


def fence_for(body: str) -> str:
    """A fence long enough to hold the body it wraps.

    CommonMark closes a fence with a run of backticks at least as long
    as the one that opened it. A body that contains a fence therefore
    needs a longer fence to hold it — otherwise the fence ends early
    and the rest of the block is read as prose rather than as code.

    Args:
        body: The text the fence wraps.

    Returns:
        The fence, as a run of backticks.
    """
    longest = 0
    run = 0
    for character in body:
        if character == "`":
            run += 1
            longest = max(longest, run)
        else:
            run = 0
    return "`" * max(3, longest + 1)


def unclosed_fence_start(text: str) -> int | None:
    """Where the fence still open at the end of the text begins.

    Args:
        text: The text to scan.

    Returns:
        The offset the open fence starts at, or None when every fence
        in the text is closed.
    """
    open_at: int | None = None
    open_run = 0
    for match in _FENCE_RUN.finditer(text):
        run = len(match.group(1))
        rest = match.group(2).strip()
        if open_at is None:
            open_at = match.start()
            open_run = run
        elif not rest and run >= open_run:
            open_at = None
            open_run = 0
    return open_at


#: A code-block language name is a short identifier. A harvested page
#: declares its own fences, so the token is attacker-controlled; one that
#: is not an identifier is reported as ``other`` rather than
#: interpolated.
_LANGUAGE_TOKEN_RE = re.compile(r"^[a-z0-9_+.-]{1,32}$")

#: The Markdown inline characters that would otherwise change the
#: structure of the line they land in.
_MARKDOWN_INLINE_RE = re.compile(r"([\\`*_\[\]|])")


def escape_inline(text: str) -> str:
    """Text safe to interpolate into a Markdown line.

    A harvested page controls its own title and declares its own code
    languages, and the worksheet is a Markdown document that a person
    opens in a renderer. Raw interpolation would let a page put HTML in
    the document — ``<img src=x onerror=...>`` is script in any
    permissive renderer — or Markdown metacharacters in a position that
    changes the structure around it.

    Two layers, in this order. HTML first, so the entities the second
    layer introduces are not themselves escaped; then the Markdown
    inline metacharacters, so the text renders as the characters it
    is.

    Args:
        text: The text to escape.

    Returns:
        The text, escaped for a Markdown line.
    """
    return _MARKDOWN_INLINE_RE.sub(r"\\\1", html.escape(text, quote=True))


def language_label(language: str) -> str:
    """A code-block language name safe to print in the worksheet.

    A harvested page declares its own code fences, so the language
    token is attacker-controlled. A language name is a short
    identifier; one that is not an identifier is reported as ``other``
    rather than interpolated.

    Args:
        language: The declared language token.

    Returns:
        The token, or ``other`` when it is not a language identifier.
    """
    token = language.strip().lower()
    if _LANGUAGE_TOKEN_RE.match(token):
        return token
    return "other"


def candidate_id(url: str) -> str:
    """The dataset spec's ``source-{hash}`` identifier for a URL.

    Args:
        url: The document's URL.

    Returns:
        A stable identifier derived from the URL.
    """
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
    return f"source-{digest[:12]}"


def domain_for(url: str) -> str:
    """The host of a URL, without its ``www.`` prefix.

    Args:
        url: The document's URL.

    Returns:
        The domain name.
    """
    host = urlparse(url).netloc.lower()
    return host.removeprefix("www.")


def host_of(url: str) -> str:
    """The host of a URL, without its port and its ``www.`` prefix.

    Args:
        url: The URL to read.

    Returns:
        The host name.
    """
    hostname = urlparse(url).hostname or ""
    return hostname.lower().removeprefix("www.")


def language_for(url: str) -> str:
    """The language of a source, from its sub-domain.

    The seed list carries a handful of non-English sources, and the
    corpus records a language; a sub-domain is the only signal the
    harvester has without a language detector.

    Args:
        url: The document's URL.

    Returns:
        An ISO 639-1 code, defaulting to ``"en"``.
    """
    host = urlparse(url).netloc.lower()
    label = host.split(".")[0] if host.count(".") >= 2 else ""
    return _LANGUAGE_BY_SUBDOMAIN.get(label, "en")


def build_candidate(
    url: str,
    source_type: str,
    tags: list[str],
    title: str | None,
    content: str,
    language: str = "en",
) -> dict:
    """A candidate record: the mechanical fields filled, the labels empty.

    Args:
        url: The document's URL.
        source_type: One of the dataset spec's source types.
        tags: Categorisation tags for the document.
        title: The extracted title, if there was one.
        content: The full extracted text, before truncation.
        language: An ISO 639-1 code.

    Returns:
        The candidate record.
    """
    blocks = extract_code_blocks(content)
    stored = content[:CONTENT_LIMIT]
    open_at = unclosed_fence_start(stored)
    if open_at is not None:
        # The truncation landed inside a code block. Cutting there
        # instead leaves the document's markdown balanced: the reader
        # sees prose where the code was, and the extractor reads the
        # rest of the document as code.
        stored = stored[:open_at].rstrip("\n")
    return {
        "id": candidate_id(url),
        "source": url,
        "source_type": source_type,
        "title": title,
        "content": stored,
        "content_length": len(content),
        "word_count": len(stored.split()),
        "label": None,
        "scores": {},
        "annotator": None,
        "annotated_at": None,
        "notes": "",
        "language": language,
        "has_code": bool(blocks),
        "code_languages": sorted({block.language for block in blocks}),
        "domain": domain_for(url),
        "tags": tags,
    }


def worksheet(candidates: list[dict]) -> str:
    """The markdown worksheet for the human labelling pass.

    The annotator judges the *extracted* text, not the live page — the
    extraction is what removed the navigation, the cookie banner and
    the footer, and those removals are part of what the rubric scores.
    So the worksheet carries the extracted text, not just the URL.

    Args:
        candidates: The candidate records.

    Returns:
        The worksheet, as markdown.
    """
    lines = [
        "# Content Quality — Labelling Worksheet",
        "",
        "Read the rubric first: `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md`.",
        "",
        "For each candidate below, judge the **extracted text** as it",
        "appears here — that is the text the scorer sees. Fill the five",
        "dimension scores, the aggregate label, and a note saying why.",
        "",
        "**Put the labels in the CSV**, not in this file:",
        "`data/ml/quality-labels-template.csv` carries one row per",
        "candidate, keyed by its id.",
        "",
        "| Dimension | 1 | 2 | 3 | 4 | 5 |",
        "|---|---|---|---|---|---|",
        "| readability | Unusable | Hard to read | Plain | Clear | Effortless |",
        "| depth | Surface | Some detail | Moderate | Deep | Exhaustive |",
        "| completeness | Stub | Partial | Usable | Complete | Exhaustive |",
        "| accuracy | Wrong | Outdated | Mostly right | Right | Verified |",
        "| relevance | Off topic | Adjacent | Related | Direct | Core |",
        "",
    ]

    for index, candidate in enumerate(candidates, start=1):
        content = candidate.get("content", "")
        fence = fence_for(content)
        title = escape_inline(one_line(candidate.get("title") or candidate["source"]))
        lines.extend(
            [
                f"## {index}. {title}",
                "",
                f"- **Source**: {escape_inline(candidate['source'])}",
                f"- **Id**: `{candidate['id']}`",
                (
                    f"- **Type**: {escape_inline(candidate['source_type'])} · "
                    f"**language**: {escape_inline(candidate.get('language', 'en'))} · "
                    f"**words**: {candidate.get('word_count', 0)}"
                ),
                (
                    f"- **Code**: {'yes — ' + ', '.join(language_label(language) for language in candidate.get('code_languages', [])) if candidate.get('has_code') else 'no'}"
                ),
                f"- **Tags**: {', '.join(escape_inline(tag) for tag in candidate.get('tags', []))}",
                "",
                f"{fence}text",
                content,
                fence,
                "",
            ]
        )

    return "\n".join(lines)


def labels_template(candidates: list[dict]) -> str:
    """The CSV the annotator fills the labels into.

    A spreadsheet is the right shape for forty rows of numbers, and a
    CSV parses back mechanically — which a markdown table does not.
    The worksheet carries the text to judge; this carries the answer.

    Args:
        candidates: The candidate records.

    Returns:
        The template, as CSV text.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["id", "source", "label", *DIMENSIONS, "notes"])
    for candidate in candidates:
        writer.writerow(
            [candidate["id"], candidate["source"], "", "", "", "", "", "", ""]
        )
    return buffer.getvalue()


def tags_for_seed(seed: dict) -> list[str]:
    """The categorisation tags of a harvested document.

    A seed that expects a status other than 200 is an error page, and
    the tag says so — but a seed that already names the tag keeps it
    once. A dataset field that lists the same tag twice reads as two
    facts to whoever counts them.

    Args:
        seed: The seed record.

    Returns:
        The tags, in order.
    """
    tags = list(seed.get("tags", []))
    expect_status = int(seed.get("expect_status", 200))
    if expect_status != 200 and "error-page" not in tags:
        tags.append("error-page")
    return tags


def labels_template_is_filled(path: Path) -> bool:
    """Whether a labels template already carries an annotator's work.

    The template is written on every harvest, and the annotator fills
    it in. A template that already carries a label, a score or a note
    is a labelling pass, so it is left alone — a re-run must not wipe
    an hour of reading.

    Args:
        path: The labels template.

    Returns:
        ``True`` when the template carries work that is not the
        harvester's own.
    """
    if not path.exists():
        return False
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
    except OSError, csv.Error:
        return False
    for row in rows:
        for column, value in row.items():
            if column in ("id", "source", None):
                continue
            if (value or "").strip():
                return True
    return False


def write_labels_template(path: Path, content: str) -> bool:
    """Write the annotator's template, unless it already carries work.

    Args:
        path: Where the template lives.
        content: The template to write.

    Returns:
        ``True`` when the template was written, ``False`` when an
        annotator's work was found and left alone.
    """
    if labels_template_is_filled(path):
        return False
    path.write_text(content, encoding="utf-8")
    return True


class Fetcher:
    """Fetches documents, honouring each host's robots.txt.

    The seed list is a file in the repo, but a page is not: it decides
    where its own redirects go. So the fetcher does not follow
    redirects blindly. It follows them one hop at a time, and every
    hop is checked again — the address it resolves to, and the
    robots.txt of the host it lands on — because the host that
    started the chain is not necessarily the host that answers.

    The check and the connection are the same lookup. A host name is
    resolved once and the connection is made to the address that came
    back, so a name that answers one way when it is checked and another
    way when it is dialled — the rebinding attack — has no second
    lookup to act in. The name itself is kept in the Host header and in
    the TLS handshake, so the server still sees the host it expects and
    the certificate is still checked against it.

    And the host has to be one the seeds name. A public address is
    not enough on its own: the question a redirect raises is "is this
    the document the seed meant", and the seed list is what answers
    it.
    """

    def __init__(
        self,
        allowed_hosts: set[str],
        delay: float = 0.75,
        timeout: float = 20.0,
        client: httpx.Client | None = None,
        resolver: Callable[[str], list[str]] = resolve_public_addresses,
    ) -> None:
        """Build the fetcher.

        Args:
            allowed_hosts: The hosts that may be fetched. A redirect
                that lands outside the set is not followed. There is
                no default: a fetcher that could fetch anything is a
                fetcher with no host set, and a host set that is
                optional is a host set that is one call away from
                being off.
            delay: Seconds to wait between requests.
            timeout: Per-request timeout in seconds.
            client: The HTTP client to use; one is built when this is
                not given.
            resolver: How a host name is looked up.
        """
        self._delay = delay
        self._timeout = timeout
        self._resolver = resolver
        self._allowed_hosts = allowed_hosts
        self._robots: dict[str, RobotFileParser] = {}
        self._last_request = 0.0
        self._client = client or httpx.Client(
            follow_redirects=False,
            timeout=timeout,
            headers={"User-Agent": USER_AGENT},
        )

    def close(self) -> None:
        """Close the underlying client."""
        self._client.close()

    def allowed(self, url: str) -> bool:
        """Whether this host's robots.txt permits the URL.

        Args:
            url: The document's URL.

        Returns:
            True when the fetch is permitted.
        """
        host = urlparse(url).netloc.lower()
        if host not in self._robots:
            self._robots[host] = self._load_robots(host)
        return self._robots[host].can_fetch(USER_AGENT, url)

    def _load_robots(self, host: str) -> RobotFileParser:
        """Read a host's robots.txt.

        A host that publishes no rules is permitted. A host whose rules
        cannot be read is not: a harvester that treats "I could not read
        the policy" as "there is no policy" fetches whatever it is told
        to.

        Args:
            host: The host to ask.

        Returns:
            The parser carrying that host's rules.
        """
        parser = RobotFileParser()
        response = self._get(f"https://{host}/robots.txt")
        if response is None:
            parser.disallow_all = True
            return parser
        if response.status_code in (404, 410):
            parser.allow_all = True
            return parser
        if response.status_code >= 400:
            parser.disallow_all = True
            return parser
        parser.parse(response.text.splitlines())
        return parser

    def _get(self, url: str) -> httpx.Response | None:
        """Fetch one URL, dialling the address that was validated.

        Args:
            url: The URL to fetch.

        Returns:
            The response, or None when the URL may not be fetched or
            the request failed.
        """
        addresses = public_addresses_for(url, self._resolver)
        if not addresses:
            return None
        if host_of(url) not in self._allowed_hosts:
            return None

        parsed = urlparse(url)
        host = parsed.hostname or ""
        address = addresses[0]
        literal = f"[{address}]" if ":" in address else address
        port = parsed.port
        default_port = 443 if parsed.scheme == "https" else 80
        if port and port != default_port:
            literal = f"{literal}:{port}"
        pinned = urlunparse(parsed._replace(netloc=literal))
        host_header = host if port in (None, default_port) else f"{host}:{port}"

        try:
            return self._client.get(
                pinned,
                headers={"Host": host_header},
                extensions={"sni_hostname": host},
            )
        except httpx.HTTPError:
            return None

    def _wait(self) -> None:
        """Space the requests so a run reads like a reader."""
        elapsed = time.monotonic() - self._last_request
        if elapsed < self._delay:
            time.sleep(self._delay - elapsed)
        self._last_request = time.monotonic()

    def fetch(
        self, url: str, expect_status: int = 200
    ) -> tuple[str | None, str] | None:
        """Fetch and extract one document.

        Args:
            url: The document's URL.
            expect_status: The status the seed expects. A seed may
                deliberately point at an error page, so a 404 is only
                fetched when the seed asks for it.

        Returns:
            The title and the extracted text, or None when the fetch
            failed or the host does not permit it.
        """
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            if not public_addresses_for(current, self._resolver):
                return None
            if not self.allowed(current):
                return None

            self._wait()
            response = self._get(current)
            if response is None:
                return None

            if response.status_code in _REDIRECT_STATUSES:
                location = response.headers.get("location")
                if not location:
                    return None
                current = urljoin(current, location)
                continue

            if response.status_code != expect_status:
                return None

            return extract_document(response.text, current)

        return None


def language_of(element) -> str:
    """The language of a code block, from the classes around it.

    Sphinx renders ``.. code-block:: python`` as a div with the class
    ``highlight-python``; GitHub-flavoured markdown renders it as a
    ``language-python`` class. Both name the language in a class, and
    both name it on an *ancestor* of the code element.

    Args:
        element: The code element.

    Returns:
        The language, or an empty string when there is none.
    """
    for node in [element, *element.parents]:
        for name in node.get("class") or []:
            for prefix in ("highlight-", "language-", "lang-"):
                if name.startswith(prefix):
                    return name[len(prefix) :]
    return ""


def element_to_markdown(element) -> str:
    """One element of the selected content, as markdown.

    Args:
        element: The element.

    Returns:
        Its markdown.
    """
    name = getattr(element, "name", None)
    if name is None:
        return str(element).strip()
    if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
        return f"{'#' * int(name[1])} {element.get_text(' ', strip=True)}"
    if name == "p":
        return element.get_text(" ", strip=True)
    if name == "pre":
        code = element.find("code")
        source = code if code is not None else element
        body = source.get_text("\n").strip("\n")
        fence = fence_for(body)
        return f"{fence}{language_of(source)}\n{body}\n{fence}"
    if name in ("ul", "ol"):
        return "\n".join(
            f"- {item.get_text(' ', strip=True)}"
            for item in element.find_all("li", recursive=False)
        )
    if name == "table":
        return element.get_text(" | ", strip=True)
    if name in (
        "div",
        "section",
        "article",
        "main",
        "blockquote",
        "figure",
        "span",
        "body",
    ):
        return children_to_markdown(element)
    return element.get_text(" ", strip=True)


def children_to_markdown(element) -> str:
    """The children of an element, as markdown blocks.

    Args:
        element: The element.

    Returns:
        Their markdown.
    """
    parts = [
        element_to_markdown(child)
        for child in element.children
        if getattr(child, "name", None) or str(child).strip()
    ]
    return "\n\n".join(part for part in parts if part)


#: Where a document keeps its main content, in the order the harvest
#: looks for it.
_CONTENT_SELECTORS = (
    "main",
    "article",
    'div[role="main"]',
    "div#content",
    "div#main-content",
    "div.content",
    "div#mw-content-text",
    "div#bodyContent",
)

#: The words that mark a block as furniture rather than content.
_FURNITURE_WORDS = (
    "nav",
    "footer",
    "header",
    "sidebar",
    "aside",
    "menu",
    "breadcrumb",
    "comment",
    "promo",
    "newsletter",
    "subscribe",
)


def select_content(soup):
    """The element holding a document's main content.

    Args:
        soup: The parsed document.

    Returns:
        The element, or None when the document has no content.
    """
    for selector in _CONTENT_SELECTORS:
        found = soup.select_one(selector)
        if found is not None and len(found.get_text(strip=True)) > 40:
            return found

    best = None
    best_length = 0
    for element in soup.find_all(["div", "section"]):
        marker = " ".join(
            [element.get("id") or "", " ".join(element.get("class") or [])]
        ).lower()
        if any(word in marker for word in _FURNITURE_WORDS):
            continue
        length = len(element.get_text(strip=True))
        if length > best_length:
            best = element
            best_length = length
    return best


def extract_document(html: str, url: str) -> tuple[str | None, str]:
    """Extract the title and the text of an HTML document.

    The text is markdown, and it is read from the document's own HTML
    rather than from a text extractor: the corpus's samples are
    markdown, and the technical-precision metric needs the code blocks
    fenced and tagged with their language, which a plain-text
    extraction throws away.

    Args:
        html: The document's HTML.
        url: The document's URL, for the extractor.

    Returns:
        The title and the extracted text. The text is empty when the
        document has no content.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    title = None
    if soup.title and soup.title.string:
        title = soup.title.string.strip()
    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form"]):
        tag.decompose()

    root = select_content(soup) or soup.body or soup
    content = children_to_markdown(root)
    if content.strip():
        return (title, content)

    return (title, soup.get_text("\n", strip=True))


def read_jsonl(path: Path) -> list[dict]:
    """Read a JSONL file.

    Args:
        path: The file to read.

    Returns:
        Its records.
    """
    records: list[dict] = []
    if not path.exists():
        return records
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        records.append(json.loads(stripped))
    return records


def load_seeds(path: Path) -> list[dict]:
    """Read the seed list.

    Args:
        path: The seed file.

    Returns:
        The seed entries.
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    return list(payload.get("seeds", []))


def fetch_candidates(
    seeds: list[dict], delay: float
) -> tuple[list[dict], list[tuple[str, str]]]:
    """Fetch every seed and build its candidate record.

    Args:
        seeds: The seed entries.
        delay: Seconds to wait between requests.

    Returns:
        The candidate records, and the seeds that were skipped with
        the reason each was skipped.
    """
    fetcher = Fetcher(
        delay=delay,
        allowed_hosts={host_of(seed["url"]) for seed in seeds},
    )
    candidates: list[dict] = []
    skipped: list[tuple[str, str]] = []

    try:
        for seed in seeds:
            url = seed["url"]
            expect_status = int(seed.get("expect_status", 200))
            fetched = fetcher.fetch(url, expect_status=expect_status)
            if fetched is None:
                skipped.append((url, f"no response with status {expect_status}"))
                print(f"  skip {url} — no response with status {expect_status}")
                continue
            title, content = fetched
            if not content:
                skipped.append((url, "no content extracted"))
                print(f"  skip {url} — no content extracted")
                continue
            tags = tags_for_seed(seed)
            candidates.append(
                build_candidate(
                    url=url,
                    source_type=seed.get("source_type", "webpage"),
                    tags=tags,
                    title=title,
                    content=content,
                    language=language_for(url),
                )
            )
            print(f"  got  {url} — {len(content)} chars")
    finally:
        fetcher.close()

    return candidates, skipped


def main() -> None:
    """Harvest the candidates and write them out."""
    args = parse_args()

    skipped: list[tuple[str, str]] = []
    if args.from_file:
        # Render from an existing harvest, without touching the network:
        # the documents being labelled must not change under the
        # annotator's feet.
        candidates = read_jsonl(args.from_file)
        print(f"Read {len(candidates)} candidates from {args.from_file}")
    else:
        seeds = load_seeds(args.seeds)
        candidates, skipped = fetch_candidates(seeds, args.delay)

    if not args.from_file:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("w", encoding="utf-8") as handle:
            for candidate in candidates:
                handle.write(json.dumps(candidate, ensure_ascii=False) + "\n")

        print(f"\nWrote {len(candidates)} candidates to {args.out}")
        if skipped:
            print(f"Skipped {len(skipped)} seeds:")
            for url, reason in skipped:
                print(f"  {url} — {reason}")

    if args.worksheet:
        args.worksheet.write_text(worksheet(candidates), encoding="utf-8")
        print(f"Wrote the labelling worksheet to {args.worksheet}")

    if write_labels_template(args.labels, labels_template(candidates)):
        print(f"Wrote the labels template to {args.labels}")
    else:
        print(
            f"Kept {args.labels} — it already carries an annotator's labels. "
            "Pass --labels to write a fresh template elsewhere."
        )


def parse_args() -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(
        description="Harvest candidate documents for the content-quality corpus.",
    )
    parser.add_argument(
        "--seeds",
        type=Path,
        default=DEFAULT_SEEDS,
        help="The seed list to fetch (default: data/ml/quality-candidate-seeds.json).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help="Where to write the candidates (default: data/ml/content-quality-candidates.jsonl).",
    )
    parser.add_argument(
        "--worksheet",
        type=Path,
        default=DEFAULT_WORKSHEET,
        help="Where to write the labelling worksheet; pass --no-worksheet to skip it.",
    )
    parser.add_argument(
        "--no-worksheet",
        action="store_true",
        help="Do not write the labelling worksheet.",
    )
    parser.add_argument(
        "--labels",
        type=Path,
        default=DEFAULT_LABELS,
        help=(
            "Where to write the CSV the annotator fills the labels into "
            "(default: data/ml/quality-labels-template.csv)."
        ),
    )
    parser.add_argument(
        "--from-file",
        type=Path,
        default=None,
        help=(
            "Render the worksheet and the labels template from an "
            "existing harvest, without fetching anything."
        ),
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.75,
        help="Seconds to wait between requests (default: 0.75).",
    )
    args = parser.parse_args()
    if args.no_worksheet:
        args.worksheet = None
    return args


if __name__ == "__main__":
    main()
