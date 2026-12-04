"""Technical precision: how sound is the code a document carries.

The rubric's ACCURACY dimension asks whether a document's code examples
are syntactically valid, follow best practices, and use the right APIs.
Whether the *prose* is factually right is a different question: it
needs a fact-checking service or a human judgement, neither of which a
lexical scorer can answer. This module covers the mechanical half, and
reports it under a name that says which half it is.

Only code that declares its language is measured. A fenced block with no
language tag cannot be parsed safely — a SQL sample read as Python
reports a syntax error that is not there — so an untagged block is left
alone rather than measured wrongly.

The tag itself is page-supplied: a document declares its own language,
and that declaration reaches this module. What is *not* page-supplied
is the set of tags acted on. ``_LANGUAGE_MODULES`` is this repo's own
list, and a tag that is not on it is never handed to an importer — so
a document cannot point the scorer at a parser of its choosing, and a
mislabelled block is reported as unparsable rather than parsed wrongly.
"""

from __future__ import annotations

from dataclasses import dataclass
import importlib
import re
from typing import Any

#: A fence: a run of three or more backticks at the start of a line,
#: and whatever follows it on that line. CommonMark allows up to three
#: spaces of indentation before the run.
_FENCE_RUN = re.compile(r"(?m)^ {0,3}(`{3,})(.*)$")

#: The languages a parser is available for, and the module that
#: provides it. A language that is not listed is not measured.
#:
#: Python's own documentation tags its blocks ``python3``, and a tag
#: the extractor does not know is a block it cannot measure — so the
#: versioned spellings are listed alongside the plain one.
_LANGUAGE_MODULES = {
    "python": "tree_sitter_python",
    "py": "tree_sitter_python",
    "python3": "tree_sitter_python",
    "py3": "tree_sitter_python",
    "go": "tree_sitter_go",
    "golang": "tree_sitter_go",
}


@dataclass(frozen=True)
class CodeBlock:
    """A fenced code block and the language it declares.

    Attributes:
        language: The language tag on the fence, lowercased.
        source: The body of the block.
    """

    language: str
    source: str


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


def extract_code_blocks(text: str) -> list[CodeBlock]:
    """The fenced code blocks that declare a language.

    The closing rule is the one CommonMark states: a fence is closed
    by a run of backticks at least as long as the one that opened it.
    It matters for a block whose own text contains a fence — that block
    is fenced with a longer run, and without the rule the extractor
    reads the rest of it as prose and reports a block that is fine as
    unparsable.

    Args:
        text: The document to read.

    Returns:
        One block per fenced code section that names its language.
    """
    blocks: list[CodeBlock] = []
    opening: tuple[int, int, int] | None = None
    for match in _FENCE_RUN.finditer(text):
        run = len(match.group(1))
        rest = match.group(2).strip()
        if opening is None:
            opening = (match.start(), _body_start(text, match.end()), run)
            continue
        start, body_at, open_run = opening
        if rest or run < open_run:
            # This run opens another block, so the one that was open
            # never closed: it holds whatever came before this line.
            block = _block_between(text, start, body_at, match.start())
            if block is not None:
                blocks.append(block)
            opening = (match.start(), _body_start(text, match.end()), run)
            continue
        block = _block_between(text, start, body_at, match.start())
        if block is not None:
            blocks.append(block)
        opening = None
    return blocks


def _body_start(text: str, fence_end: int) -> int:
    """Where a block's body starts: after the opening fence's line.

    Args:
        text: The document the block is in.
        fence_end: Where the opening fence's line ends.

    Returns:
        The offset the body starts at.
    """
    if text[fence_end : fence_end + 1] == "\n":
        return fence_end + 1
    return fence_end


def _block_between(
    text: str, open_at: int, body_at: int, close_at: int
) -> CodeBlock | None:
    """The block between an opening fence and the line that closes it.

    Args:
        text: The document the block is in.
        open_at: Where the opening fence starts.
        body_at: Where the opening fence's line ends.
        close_at: Where the closing fence starts.

    Returns:
        The block, or None when it declares no language or is empty.
    """
    info = text[open_at:body_at].split("\n", 1)[0]
    language = info.lstrip("`").strip().lower()
    source = text[body_at:close_at]
    if not language or not source.strip():
        return None
    return CodeBlock(language=language, source=source)


def _parser_for(language: str) -> Any | None:
    """A tree-sitter parser for the language, or None if there is none.

    The import is lazy and failure is quiet: a deployment without the
    optional parser dependency gets no measurement for that language
    rather than an error. A module that is importable but names no
    language is the same case: there is no parser to measure with.

    The pointer is typed ``object`` on purpose. tree-sitter hands back a
    capsule, and its stub declares the constructor twice: once for a raw
    integer, which it has deprecated, and once for the capsule. Left
    untyped, the value reads as ``Any`` and the deprecated overload is
    the one a type checker selects.
    """
    module_name = _LANGUAGE_MODULES.get(language)
    if module_name is None:
        return None
    try:
        from tree_sitter import Language, Parser

        module = importlib.import_module(module_name)
        pointer: object = module.language()
    except ImportError, AttributeError:
        return None
    return Parser(Language(pointer))


def score_technical_precision(text: str) -> float | None:
    """The share of the document's code blocks that parse.

    A code block that does not parse is unambiguously wrong: the reader
    cannot run it, and a retrieval system that surfaces it hands the
    reader something broken. This measures that, and nothing else.

    Args:
        text: The document to score.

    Returns:
        The share of the measurable code blocks that parse, between 0.0
        and 1.0; or None when there is nothing to measure — no fenced
        block declares a language, or no parser is installed for the
        languages involved.
    """
    blocks = extract_code_blocks(text)
    if not blocks:
        return None

    parsed = 0
    measured = 0
    for block in blocks:
        parser = _parser_for(block.language)
        if parser is None:
            continue
        measured += 1
        tree = parser.parse(block.source.encode("utf-8"))
        if not tree.root_node.has_error:
            parsed += 1

    if measured == 0:
        return None
    return round(parsed / measured, 3)


__all__ = [
    "CodeBlock",
    "extract_code_blocks",
    "score_technical_precision",
]
