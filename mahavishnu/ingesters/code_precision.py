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
"""

from __future__ import annotations

from dataclasses import dataclass
import importlib
import re
from typing import Any

#: A fenced code block: the opening fence, the language declared on
#: it, the body, and the closing fence.
_FENCED_BLOCK = re.compile(r"```([^\n`]*)\n(.*?)```", re.DOTALL)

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


def extract_code_blocks(text: str) -> list[CodeBlock]:
    """The fenced code blocks that declare a language.

    Args:
        text: The document to read.

    Returns:
        One block per fenced code section that names its language.
    """
    blocks: list[CodeBlock] = []
    for match in _FENCED_BLOCK.finditer(text):
        language = match.group(1).strip().lower()
        source = match.group(2)
        if not language or not source.strip():
            continue
        blocks.append(CodeBlock(language=language, source=source))
    return blocks


def _parser_for(language: str) -> Any | None:
    """A tree-sitter parser for the language, or None if there is none.

    The import is lazy and failure is quiet: a deployment without the
    optional parser dependency gets no measurement for that language
    rather than an error.
    """
    module_name = _LANGUAGE_MODULES.get(language)
    if module_name is None:
        return None
    try:
        from tree_sitter import Language, Parser

        module = importlib.import_module(module_name)
    except ImportError:
        return None
    return Parser(Language(module.language()))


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
