"""Workaround for an upstream Harness parsing issue: YAML block scalars in agent frontmatter.

`pydantic_ai_harness.sub_agents._disk._parse_frontmatter` splits every line on
the first colon, so descriptions written as YAML folded/literal block scalars
(`description: >-`, `>-`, `|`, `|-`) are stored as the marker string (`'>-'`),
their continuation lines are dropped, and an indented continuation line that
contains a colon (for example `  tools: Read`) silently becomes its own
frontmatter key.

This patch replaces `_parse_frontmatter` with a compatible reader that also
handles block scalars (folding `>` / literal `|`, chomping `-` / `+`), keeps
block-list and scalar parsing identical, and never treats block content as
independent frontmatter keys. Remove when Harness parses these itself.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic_ai_harness.sub_agents import _disk
from pydantic_ai_pax.plugins import Plugin

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic_ai.capabilities import AgentCapability

_ORIGINAL_ATTR = "_pax_frontmatter_fix_original"
_BLOCK_INDICATORS = frozenset({">", ">-", ">+", "|", "|-", "|+"})


def _strip_quotes(value: str) -> str:
    """Drop a single layer of matching single or double quotes from a scalar."""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        return value[1:-1]
    return value


def _block_scalar(
    lines: Sequence[str], start: int, key_indent: int, indicator: str
) -> tuple[str, int]:
    """Read an indented block scalar starting at `start`; return (text, next_index)."""
    style, chomp = indicator[0], indicator[1:]
    collected: list[str] = []
    content_indent: int | None = None
    index = start
    while index < len(lines):
        raw = lines[index]
        if not raw.strip():
            collected.append("")
            index += 1
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent <= key_indent:
            break
        if content_indent is None:
            content_indent = indent
        collected.append(
            raw[content_indent:] if indent >= content_indent else raw.lstrip()
        )
        index += 1

    if chomp != "+":
        while collected and collected[-1] == "":
            collected.pop()

    if style == "|":
        text = "\n".join(collected)
    else:
        parts: list[str] = []
        paragraph: list[str] = []

        def flush() -> None:
            if paragraph:
                parts.append(" ".join(paragraph))
                paragraph.clear()

        for line in collected:
            if line == "":
                flush()
                parts.append("")
            elif line.startswith(" "):
                flush()
                parts.append(line)
            else:
                paragraph.append(line)
        flush()
        text = "\n".join(parts)

    if chomp == "-":
        text = text.rstrip("\n")
    elif chomp == "+":
        text = text + ("\n" if collected else "")
    else:
        text = text.rstrip("\n") + ("\n" if collected else "")
    return text, index


def parse_frontmatter(lines: Sequence[str]) -> dict[str, str | list[str]]:
    """Parse frontmatter lines, including YAML folded/literal block scalars."""
    result: dict[str, str | list[str]] = {}
    current_list_key: str | None = None
    index = 0
    while index < len(lines):
        raw = lines[index]
        if not raw.strip():
            index += 1
            continue
        stripped = raw.lstrip()
        if current_list_key is not None and stripped.startswith("- "):
            item = stripped[2:].strip()
            existing = result[current_list_key]
            if isinstance(existing, list) and item:
                existing.append(item)
            index += 1
            continue
        if ":" not in raw:
            current_list_key = None
            index += 1
            continue
        key, _, value = raw.partition(":")
        key = key.strip()
        value = value.strip()
        key_indent = len(raw) - len(raw.lstrip(" "))
        if value in _BLOCK_INDICATORS:
            text, index = _block_scalar(lines, index + 1, key_indent, value)
            result[key] = text
            current_list_key = None
            continue
        if value:
            result[key] = _strip_quotes(value)
            current_list_key = None
        else:
            result[key] = []
            current_list_key = key
        index += 1
    return result


def install() -> None:
    if not hasattr(_disk, _ORIGINAL_ATTR):
        setattr(_disk, _ORIGINAL_ATTR, _disk._parse_frontmatter)
    _disk._parse_frontmatter = parse_frontmatter


class FrontmatterFix(Plugin):
    """Handle YAML folded/literal block scalars in Markdown agent definitions."""

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        install()
        return ()
