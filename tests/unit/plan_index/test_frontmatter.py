"""Frontmatter parsing — the facts the index carries.

The parser used to be a hand-rolled YAML subset: scalars and block lists
of scalars only. A ``requirements:`` block (a list of mappings) and a flow
sequence (``blocks_on: []``) both parsed into strings, and a requirement's
``title:`` overwrote the document's own ``title:``. These tests pin the
shapes the corpus actually uses.
"""

from __future__ import annotations

from mahavishnu.plan_index.cron_core import _parse_frontmatter


class TestBlockListOfMappings:
    def test_requirements_parse_into_mappings(self) -> None:
        fm = _parse_frontmatter(
            "---\n"
            "status: active\n"
            "requirements:\n"
            "  - id: REQ-X-001\n"
            '    title: "Does a thing"\n'
            "    implementation_repo: akosha\n"
            "---\n"
        )
        assert fm["requirements"] == [
            {
                "id": "REQ-X-001",
                "title": "Does a thing",
                "implementation_repo": "akosha",
            }
        ]

    def test_a_requirement_title_does_not_clobber_the_document_title(self) -> None:
        fm = _parse_frontmatter(
            "---\n"
            'title: "The document title"\n'
            "requirements:\n"
            "  - id: REQ-X-001\n"
            '    title: "A requirement title"\n'
            "---\n"
        )
        assert fm["title"] == "The document title"
        assert fm["requirements"][0]["title"] == "A requirement title"

    def test_comments_inside_a_block_are_ignored(self) -> None:
        fm = _parse_frontmatter(
            "---\n"
            "requirements:\n"
            "  # a note about the block\n"
            "  - id: REQ-X-001\n"
            '    title: "Does a thing"\n'
            "---\n"
        )
        assert fm["requirements"] == [{"id": "REQ-X-001", "title": "Does a thing"}]


class TestFlowSequences:
    def test_empty_flow_sequence_is_an_empty_list(self) -> None:
        assert _parse_frontmatter("---\nblocks_on: []\n---\n")["blocks_on"] == []

    def test_flow_sequence_of_paths_is_a_list_of_strings(self) -> None:
        fm = _parse_frontmatter(
            '---\nblocks_on: ["docs/plans/a.md", "docs/plans/b.md"]\n---\n'
        )
        assert fm["blocks_on"] == ["docs/plans/a.md", "docs/plans/b.md"]


class TestScalars:
    def test_bare_quoted_and_null_scalars(self) -> None:
        fm = _parse_frontmatter(
            "---\n"
            "status: active\n"
            'title: "A title"\n'
            "superseded_by: null\n"
            "---\n"
        )
        assert fm["status"] == "active"
        assert fm["title"] == "A title"
        assert fm["superseded_by"] is None

    def test_no_frontmatter_is_an_empty_dict(self) -> None:
        assert _parse_frontmatter("# Just a heading\n") == {}


class TestMalformedYaml:
    def test_malformed_yaml_falls_back_and_keeps_the_scalars(self) -> None:
        """A document with a syntax error degrades, it does not vanish."""
        fm = _parse_frontmatter(
            "---\n"
            "status: active\n"
            "title: An unquoted colon: here\n"
            "---\n"
        )
        assert fm["status"] == "active"
        assert fm["title"] == "An unquoted colon: here"
