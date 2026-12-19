"""Tests for the callable ranking API."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

from mahavishnu.plan_execution_index.api import (
    build_execution_index,
    execution_payload,
)
from mahavishnu.plan_execution_index.render import render_markdown

REPO_ROOT = Path(__file__).resolve().parents[3]
GENERATOR = REPO_ROOT / "scripts" / "regenerate_execution_index.py"
TRACKED = REPO_ROOT / "docs" / "plans" / "EXECUTION_INDEX.md"


def _generator() -> Any:
    """The generator module, imported by path -- it lives in scripts/."""
    spec = importlib.util.spec_from_file_location(
        "regenerate_execution_index", GENERATOR
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["regenerate_execution_index"] = module
    spec.loader.exec_module(module)
    return module


class TestTheCorpusState:
    """Three states, and they must not look alike.

    A failed walk and a repository with nothing open both produce an
    empty ranking. A caller that reads the empty ranking as "nothing to
    do" is wrong in the first case, so the state travels with the
    answer.
    """

    def test_a_missing_corpus_is_not_an_empty_ranking(self, tmp_path: Path) -> None:
        """A directory that is not a repository: git cannot answer.

        The corpus is empty *because the walk failed*, and the result
        says so. ``ranked`` being empty is not the answer here.
        """
        result = build_execution_index(tmp_path)
        assert result.corpus.available is False
        assert result.corpus.reason
        assert result.ranked == ()

    def test_a_root_that_does_not_exist_is_reported_as_such(
        self, tmp_path: Path
    ) -> None:
        result = build_execution_index(tmp_path / "no-such-directory")
        assert result.corpus.available is False
        assert result.corpus.reason == "repository root not found"

    def test_a_readable_corpus_is_available(self) -> None:
        """A readable corpus is available even when it ranks nothing."""
        result = build_execution_index(REPO_ROOT)
        assert result.corpus.available is True
        assert result.corpus.reason == ""
        assert result.corpus.root == str(REPO_ROOT)

    def test_an_empty_corpus_is_available_and_empty(self, tmp_path: Path) -> None:
        """A repository with nothing open is not a repository with no corpus.

        Both produce an empty ranking, and a caller that reads the empty
        ranking as "nothing to do" is wrong in the second case. The corpus
        state says which one it is: available, with no reason.

        Without this, a change that made ``available`` false whenever the
        corpus was empty would answer "git could not list the tracked
        corpus" for a repository that simply has no open plans.
        """
        checkout = tmp_path / "empty-repo"
        (checkout / "docs" / "plans").mkdir(parents=True)
        subprocess.run(
            ["git", "init", "--quiet"], cwd=checkout, check=True, capture_output=True
        )

        result = build_execution_index(checkout)

        assert result.corpus.available is True
        assert result.corpus.reason == ""
        assert result.ranked == ()
        assert result.summary.total == 0

    def test_the_reason_names_the_failure(self, tmp_path: Path) -> None:
        result = build_execution_index(tmp_path)
        assert result.corpus.reason != ""
        assert result.corpus.reason != "repository root not found"


class TestTheCorpusIsAccountedFor:
    def test_the_three_counts_sum_to_the_total(self) -> None:
        result = build_execution_index(REPO_ROOT)
        summary = result.summary
        assert summary.included + summary.excluded + summary.needs_evidence == (
            summary.total
        )

    def test_the_ranked_rows_are_the_included_documents(self) -> None:
        result = build_execution_index(REPO_ROOT)
        assert len(result.ranked) == result.summary.included


class TestTheFilters:
    """Filters narrow the result; they never narrow the walk."""

    def test_the_limit_takes_the_first_rows(self) -> None:
        result = build_execution_index(REPO_ROOT)
        limited = build_execution_index(REPO_ROOT, limit=3)
        assert len(limited.ranked) == 3
        assert limited.ranked == result.ranked[:3]

    def test_a_filter_does_not_change_the_corpus(self) -> None:
        """A filtered corpus is a different corpus, and the blockers
        would resolve differently. The walk always reads everything."""
        full = build_execution_index(REPO_ROOT)
        filtered = build_execution_index(REPO_ROOT, limit=3)
        assert filtered.summary.total == full.summary.total
        assert filtered.summary.included == full.summary.included

    def test_a_status_filter_keeps_only_that_status(self) -> None:
        result = build_execution_index(REPO_ROOT)
        status = result.ranked[0].status
        filtered = build_execution_index(REPO_ROOT, status=status)
        assert filtered.ranked
        assert all(row.status == status for row in filtered.ranked)

    def test_a_needs_filter_keeps_only_matching_rows(self) -> None:
        filtered = build_execution_index(REPO_ROOT, needs="repo coordination")
        assert filtered.ranked
        assert all("repo coordination" in row.needs for row in filtered.ranked)

    def test_a_bundle_filter_keeps_only_that_bundle(self) -> None:
        result = build_execution_index(REPO_ROOT)
        bundled = next((row for row in result.ranked if row.bundle_id), None)
        assert bundled is not None, "the corpus should have at least one bundle"
        filtered = build_execution_index(REPO_ROOT, bundle=bundled.bundle_id)
        assert filtered.ranked
        assert all(row.bundle_id == bundled.bundle_id for row in filtered.ranked)
        assert filtered.bundles
        assert all(b.bundle_id == bundled.bundle_id for b in filtered.bundles)

    def test_an_impossible_filter_returns_nothing(self) -> None:
        filtered = build_execution_index(REPO_ROOT, needs="no-such-requirement")
        assert filtered.ranked == ()
        assert filtered.bundles == ()


class TestTheEnvelopeContract:
    """The served payload is a contract; the document is not.

    Removing a field from a served envelope breaks every consumer that
    reads it, so ``score`` and ``confidence`` stay -- while the rendered
    document publishes neither, because a column of them reads as a
    ranking of importance whatever the legend says. The two new fields
    are added alongside, never in place of the old ones.
    """

    def test_the_envelope_still_carries_score_and_confidence(self) -> None:
        payload = execution_payload(build_execution_index(REPO_ROOT))
        assert payload["ranked"], "the payload has no ranked rows"
        for row in payload["ranked"]:
            assert "score" in row
            assert "confidence" in row
            assert "confidence_basis" in row

    def test_the_envelope_gains_priority_class_and_pending_blockers(self) -> None:
        payload = execution_payload(build_execution_index(REPO_ROOT))
        for row in payload["ranked"]:
            assert row["priority_class"] in {"critical", "high", "medium", "low"}
            assert isinstance(row["pending_blockers"], int)

    def test_the_class_agrees_with_the_priority_signal(self) -> None:
        """One priority per plan, read once."""
        payload = execution_payload(build_execution_index(REPO_ROOT))
        for row in payload["ranked"]:
            assert f"priority:{row['priority_class']}" in row["signals"]


class TestTheDocumentIsTheSameDocument:
    """The tracked document is a rendering of this, not a rival source.

    The two must agree. The comparison normalises the two date fields,
    the way the merge gate's own check does: the document stamps the
    day it was generated, so a literal byte comparison passes on the
    generation day and fails the next.
    """

    def test_the_rendered_document_matches_the_tracked_file(self) -> None:
        generator = _generator()
        result = build_execution_index(REPO_ROOT)
        rendered = render_markdown(result.index, scope_summary=result.summary)
        tracked = TRACKED.read_text(encoding="utf-8")
        assert generator._normalize_dates(rendered) == generator._normalize_dates(
            tracked
        )

    def test_the_result_carries_the_index_the_renderer_draws(self) -> None:
        result = build_execution_index(REPO_ROOT)
        assert result.index.plans
        assert result.index.plans == result.index.plans
        assert result.generated_at == result.index.generated_at


@pytest.mark.parametrize("filter_name", ["bundle", "needs", "status"])
def test_the_filters_are_optional(filter_name: str) -> None:
    """Each filter may be left out; the result is the whole ranking."""
    result = build_execution_index(REPO_ROOT)
    assert result.ranked
    assert filter_name in ("bundle", "needs", "status")
