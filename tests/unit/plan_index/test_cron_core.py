"""Tests for plan_index cron_core.run_rebuild_cycle.

REQ-PLAN-014/15/16: The cycle acquires a MCP-backed mutex, scans
records (when repo_root is provided), upserts via the rebuilder, and
appends failures to a bounded recent_errors DLQ (max 20 entries).

Also covers the tracked-only corpus filter and the repository-root
resolver: the tracked document must be a function of the repository, not
of the machine it was generated on.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
from unittest.mock import patch

import pytest

from mahavishnu.plan_index import cron_core
from mahavishnu.plan_index.cron_core import (
    _CORPUS_PATHSPECS,
    PROJECT_ROOT_ENV_VAR,
    REBUILD_LOCK_HOLDER_KEY,
    RebuildOutcome,
    discover_records,
    resolve_project_root,
    run_rebuild_cycle,
)
from mahavishnu.plan_index.rebuild import PlanIndexRebuilder
from mahavishnu.plan_index.record import PlanRecord
from mahavishnu.plan_index.store import PlanIndexStore
from mahavishnu.plan_index.testing import FakeMCP

REPO_ROOT = Path(__file__).resolve().parents[3]


def _fake_records() -> list[PlanRecord]:
    return [
        PlanRecord(
            plan_id="11111111111111111111111111111111",
            path="docs/plans/2026-09-10-foo.md",
            title="Foo",
            status="active",
            role="implementation",
            topic="routing-composition",
            date="2026-09-10",
            last_reviewed="2026-09-10",
            superseded_by=None,
            blocks_on=[],
            sha="f" * 40,
            repo="https://github.com/lesleslie/mahavishnu",
            updated_at_ms=1700000000000,
        ),
        PlanRecord(
            plan_id="22222222222222222222222222222222",
            path="docs/plans/2026-09-10-bar.md",
            title="Bar",
            status="active",
            role="implementation",
            topic="routing-composition",
            date="2026-09-10",
            last_reviewed="2026-09-10",
            superseded_by=None,
            blocks_on=[],
            sha="e" * 40,
            repo="https://github.com/lesleslie/mahavishnu",
            updated_at_ms=1700000000000,
        ),
    ]


class TestRunRebuildCycleRealScan:
    @pytest.mark.asyncio
    async def test_cycles_total_increments_even_on_partial_failure(self) -> None:
        store = PlanIndexStore(FakeMCP())
        rebuilder = PlanIndexRebuilder()
        with patch(
            "mahavishnu.plan_index.cron_core.discover_records",
            return_value=_fake_records(),
        ):
            with patch.object(
                rebuilder,
                "upsert_all",
                return_value=(1, 1, [{"path_hash": "h", "err": "boom"}]),
            ):
                outcome: RebuildOutcome = await run_rebuild_cycle(
                    store,
                    rebuilder,
                    repo_root=Path("/tmp/fake"),
                )
        assert outcome.cycles_total == 1
        assert outcome.successful_cycles_total == 0

    @pytest.mark.asyncio
    async def test_successful_cycles_only_increments_on_full_success(self) -> None:
        store = PlanIndexStore(FakeMCP())
        rebuilder = PlanIndexRebuilder()
        with patch(
            "mahavishnu.plan_index.cron_core.discover_records",
            return_value=_fake_records(),
        ):
            outcome = await run_rebuild_cycle(
                store,
                rebuilder,
                repo_root=Path("/tmp/fake"),
            )
        assert outcome.errors == 0
        assert outcome.successful_cycles_total == 1
        entities_raw = await store._mcp.get("plan_index/meta/entities_count")
        assert int(entities_raw) == outcome.entities_count

    @pytest.mark.asyncio
    async def test_recent_errors_bounded_at_20(self) -> None:
        store = PlanIndexStore(FakeMCP())
        rebuilder = PlanIndexRebuilder()
        mcp = store._mcp
        seed = [
            {"ts_ms": i, "op": "upsert", "err": "old", "ctx": {}} for i in range(25)
        ]
        await mcp.put("plan_index/meta/recent_errors", json.dumps(seed))
        with patch(
            "mahavishnu.plan_index.cron_core.discover_records",
            return_value=_fake_records(),
        ):
            with patch.object(
                rebuilder,
                "upsert_all",
                return_value=(0, 1, [{"path_hash": "h", "err": "boom"}]),
            ):
                await run_rebuild_cycle(store, rebuilder, repo_root=Path("/tmp/fake"))
        recent_raw = await mcp.get("plan_index/meta/recent_errors")
        recent: list[dict[str, object]] = json.loads(recent_raw) if recent_raw else []
        assert len(recent) <= 20


_PLAN = """---
status: active
role: implementation
kind: plan
date: 2026-11-29
last_reviewed: 2026-11-29
title: "{title}"
---

# {title}
"""


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=str(repo),
        check=True,
        capture_output=True,
        text=True,
    )


def _write_plan(repo: Path, name: str, title: str) -> Path:
    """Write one plan document under the repo's ``docs/plans/``."""
    path = repo / "docs" / "plans" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_PLAN.format(title=title))
    return path


@pytest.fixture
def repo_with_one_committed_plan(tmp_path: Path) -> Path:
    """A git repo with one committed plan and one untracked draft."""
    repo = tmp_path / "repo"
    _write_plan(repo, "2026-11-29-a.md", "A")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "add a plan")
    _write_plan(repo, "2026-11-29-draft.md", "Draft")
    return repo


class TestTrackedOnlyCorpus:
    """The corpus of a tracked document must be the repository's, not the
    machine's.

    An untracked local draft in ``docs/plans/`` enters the corpus when
    the walk is unfiltered, so the document rendered from it depends on
    the working tree it was rendered from. The filter is opt-in because
    the *other* plan index deliberately matches the filesystem.
    """

    def test_the_default_corpus_still_matches_the_filesystem(
        self, repo_with_one_committed_plan: Path
    ) -> None:
        """The other index's contract: untracked files are included."""
        paths = {r.path for r in discover_records(repo_with_one_committed_plan)}
        assert "docs/plans/2026-11-29-draft.md" in paths

    def test_the_tracked_only_corpus_excludes_an_untracked_draft(
        self, repo_with_one_committed_plan: Path
    ) -> None:
        paths = {
            r.path
            for r in discover_records(repo_with_one_committed_plan, tracked_only=True)
        }
        assert paths == {"docs/plans/2026-11-29-a.md"}

    def test_the_tracked_only_corpus_includes_a_staged_but_uncommitted_plan(
        self, repo_with_one_committed_plan: Path
    ) -> None:
        """A plan that has been ``git add``ed is tracked.

        The corpus is walked in exactly the window where a plan is
        staged and about to be committed. Reading HEAD instead would
        leave the corpus one commit behind the documents it describes.
        """
        _git(repo_with_one_committed_plan, "add", "docs/plans/2026-11-29-draft.md")
        paths = {
            r.path
            for r in discover_records(repo_with_one_committed_plan, tracked_only=True)
        }
        assert paths == {
            "docs/plans/2026-11-29-a.md",
            "docs/plans/2026-11-29-draft.md",
        }

    def test_the_tracked_only_corpus_is_empty_when_git_cannot_answer(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """No repository, no corpus -- and the reason is logged.

        It must not quietly fall back to the unfiltered walk: a corpus
        that reverted to "everything on disk" would reintroduce the very
        machine-dependence the filter exists to remove.
        """
        repo = tmp_path / "not-a-repo"
        _write_plan(repo, "2026-11-29-a.md", "A")
        # Stop git from searching above the temporary directory, so the
        # "not a repository" answer is the only answer.
        monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))

        with caplog.at_level("ERROR"):
            records = discover_records(repo, tracked_only=True)

        assert records == []
        assert "could not list the tracked corpus files" in caplog.text

    def test_the_filter_costs_exactly_one_extra_fork(
        self, repo_with_one_committed_plan: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The fork budget does not grow with the document count."""
        calls: list[list[str]] = []
        real_run = subprocess.run

        def _counting_run(args, *a, **kw):
            calls.append(list(args))
            return real_run(args, *a, **kw)

        monkeypatch.setattr(subprocess, "run", _counting_run)

        discover_records(repo_with_one_committed_plan, tracked_only=True)

        listing = [c for c in calls if c[:2] == ["git", "ls-files"]]
        assert len(listing) == 1, f"expected one ls-files fork, got {calls}"
        assert listing[0][-2:] == list(_CORPUS_PATHSPECS)

    def test_the_walk_and_the_scope_statement_name_the_same_directories(self) -> None:
        """The document states the corpus it was drew from.

        The scope table is what the document tells the reader it covers;
        the walk is what actually covers it. If they drift, the document
        describes a corpus that was never read.

        The two indexes have different corpora and each says so: the
        plan index's walk is ``docs/plans/`` and ``docs/specs/``, and the
        execution index's is those two plus the feature-tracking store.
        So the correspondence is checked *per corpus* -- the plan
        index's default against the plan index's pathspec, and the
        execution index's declaration against the pathspec its walk
        derives.
        """
        from mahavishnu.plan_execution_index.scope import (
            CORPUS_DIR_NAMES,
            corpus_directory_labels,
        )

        # The plan index's own corpus is unchanged.
        assert set(_CORPUS_PATHSPECS) == {"docs/plans", "docs/specs"}

        # The execution index's declaration is the bare names, and the
        # disclosure spelling is derived from it -- one declaration, two
        # spellings.
        assert CORPUS_DIR_NAMES == ("plans", "specs", "feature-tracking")
        assert corpus_directory_labels() == (
            "docs/plans/",
            "docs/specs/",
            "docs/feature-tracking/",
        )
        assert corpus_directory_labels() == tuple(
            f"docs/{name}/" for name in CORPUS_DIR_NAMES
        )


class TestUnmappedStatusCarry:
    """A status the index cannot read must not disappear quietly.

    The corpus feed used to drop every document whose status was outside
    the lifecycle vocabulary -- the unfilled template placeholder, the
    feature-tracking vocabulary, an unknown status, no status at all --
    so the scope table, which owns that vocabulary, never saw them and
    the ranking was silently smaller.
    """

    @staticmethod
    def _repo(tmp_path: Path) -> Path:
        repo = tmp_path / "repo"
        (repo / "docs" / "plans").mkdir(parents=True)
        for name, status in (
            ("a", "active"),
            ("b", "<built|wired|adopted>"),
            ("c", "built"),
            ("d", "not-a-status"),
        ):
            (repo / "docs" / "plans" / f"{name}.md").write_text(
                f"---\n"
                f"status: {status}\n"
                "role: implementation\n"
                "date: 2026-11-29\n"
                "last_reviewed: 2026-11-29\n"
                f"title: {name}\n"
                "---\n\n"
                f"# {name}\n",
                encoding="utf-8",
            )
        return repo

    def test_the_default_corpus_still_skips_an_unmapped_status(
        self, tmp_path: Path
    ) -> None:
        """The corpus feed's contract: it reports what the store can hold."""
        paths = {r.path for r in discover_records(self._repo(tmp_path))}
        assert paths == {"docs/plans/a.md"}

    def test_the_carried_corpus_keeps_the_raw_status(self, tmp_path: Path) -> None:
        statuses = {
            r.path: r.status
            for r in discover_records(self._repo(tmp_path), keep_unmapped_status=True)
        }
        assert statuses == {
            "docs/plans/a.md": "active",
            "docs/plans/b.md": "<built|wired|adopted>",
            "docs/plans/c.md": "built",
            "docs/plans/d.md": "not-a-status",
        }

    def test_a_carried_unmapped_status_reaches_the_scope_table(
        self, tmp_path: Path
    ) -> None:
        """The scope table now gets to decide -- and it refuses to guess."""
        from dataclasses import asdict

        from mahavishnu.plan_execution_index.scope import (
            ScopeDecision,
            UnmappedStatusError,
            scope_or_raise,
        )

        records = discover_records(self._repo(tmp_path), keep_unmapped_status=True)
        decisions: dict[str, object] = {}
        raised: list[str] = []
        for record in records:
            payload = asdict(record)
            try:
                decisions[record.path] = scope_or_raise(payload)
            except UnmappedStatusError as error:
                raised.append(error.path)

        # The feature-tracking vocabulary is mapped, not refused.
        assert decisions["docs/plans/c.md"] is ScopeDecision.INCLUDE
        # A status nobody can map is a loud failure, naming the document.
        assert sorted(raised) == ["docs/plans/b.md", "docs/plans/d.md"]


class TestScopeDisclosure:
    """The exclusions are part of the answer.

    A reader cannot tell "this is all the open work" from "this is a
    filtered subset" unless the filter is stated: 94 corpus documents,
    32 ranked, 62 excluded, and the document said only "Ranked plans:
    31".

    These tests live here rather than in
    ``tests/unit/plan_execution_index/test_scope.py`` only because that
    file is owned by another agent working in parallel; they belong
    there.
    """

    @staticmethod
    def _corpus() -> list[dict[str, object]]:
        return [
            {
                "path": "docs/plans/open.md",
                "status": "active",
                "role": "implementation",
            },
            {"path": "docs/plans/draft.md", "status": "draft", "role": "canonical"},
            {
                "path": "docs/plans/closed.md",
                "status": "shipped",
                "role": "implementation",
            },
            {
                "path": "docs/plans/finished.md",
                "status": "complete",
                "role": "implementation",
            },
            {
                "path": "docs/plans/historic.md",
                "status": "active",
                "role": "historical",
            },
            {
                "path": "docs/plans/an-audit.md",
                "status": "active",
                "role": "implementation",
                "kind": "audit",
            },
            {
                "path": "docs/plans/unknown.md",
                "status": "<built|wired|adopted>",
                "role": "canonical",
            },
            {
                "path": "docs/plans/unmapped.md",
                "status": "not-a-status",
                "role": "canonical",
            },
            {
                "path": "docs/specs/a-spec.md",
                "status": "partial",
                "role": "canonical",
                "kind": "spec",
            },
        ]

    def test_every_document_is_accounted_for(self) -> None:
        from mahavishnu.plan_execution_index.scope import summarize_scope

        summary = summarize_scope(self._corpus())

        assert summary.total == len(self._corpus())
        assert (
            summary.included + summary.excluded + summary.needs_evidence
            == summary.total
        )

    def test_each_exclusion_reason_is_counted_separately(self) -> None:
        from mahavishnu.plan_execution_index.scope import ScopeReason, summarize_scope

        summary = summarize_scope(self._corpus())

        counts = dict(summary.by_reason)
        assert counts[ScopeReason.CLOSED_STATUS] == 2
        assert counts[ScopeReason.ROLE_OUT_OF_SCOPE] == 1
        assert counts[ScopeReason.KIND_OUT_OF_SCOPE] == 1
        assert summary.excluded == 4
        assert summary.needs_evidence == 2
        assert summary.included == 3

    def test_the_lines_state_the_scope_and_the_counts(self) -> None:
        from mahavishnu.plan_execution_index.scope import (
            scope_summary_lines,
            summarize_scope,
        )

        lines = scope_summary_lines(summarize_scope(self._corpus()))
        text = "\n".join(lines)

        assert "- Scope:" in text
        assert "docs/plans/" in text and "docs/specs/" in text
        assert "- Corpus documents: 9" in text
        assert "- Excluded from the ranking: 4" in text
        assert "closed status: 2" in text
        assert "role out of scope: 1" in text
        assert "kind out of scope: 1" in text
        assert "- Needs evidence: 2" in text

    def test_the_decision_and_the_reason_never_disagree(self) -> None:
        """``is_in_scope`` is the decision; ``scope_outcome`` is the same
        decision with its reason. They must never drift apart."""
        from mahavishnu.plan_execution_index.scope import is_in_scope, scope_outcome

        for record in self._corpus():
            outcome = scope_outcome(record)
            assert is_in_scope(record) is outcome.decision

    def test_the_real_corpus_is_fully_accounted_for(self) -> None:
        from mahavishnu.plan_execution_index.scope import summarize_scope

        records = [
            {"status": r.status, "role": r.role, "kind": r.kind}
            for r in discover_records(REPO_ROOT, tracked_only=True)
        ]
        summary = summarize_scope(records)

        assert summary.total == len(records)
        assert (
            summary.included + summary.excluded + summary.needs_evidence
            == summary.total
        )
        assert summary.included > 0, "no corpus document is open work"
        assert summary.excluded > 0, "no corpus document is closed work"


class TestResolveProjectRoot:
    """The repository root, resolved without the installed package's help.

    ``surfaces.py`` resolved the project root from ``Path(__file__)``,
    which is ``site-packages`` for an installed package -- so the
    repository's own skills were never found, and the tracked document
    rendered differently on a machine with the package installed.

    The root now answers in three steps: the environment override, then
    the checkout this package was installed from, then a walk up from the
    working directory. The middle step is what makes the corpus
    independent of where the server was launched -- a server started in
    a worktree, or in a sibling repository, answered from *that*
    repository's documents before.
    """

    def test_the_environment_override_wins(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(PROJECT_ROOT_ENV_VAR, str(tmp_path))
        assert resolve_project_root() == tmp_path

    def test_the_installed_checkout_wins_over_the_working_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A server answers from its own checkout, not from where it stands."""
        elsewhere = tmp_path / "elsewhere"
        (elsewhere / ".git").mkdir(parents=True)
        monkeypatch.chdir(elsewhere)

        resolved = resolve_project_root()

        assert resolved is not None
        assert resolved != elsewhere.resolve()
        assert (resolved / ".git").exists()

    def test_the_nearest_repository_above_the_anchor_is_found(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(cron_core, "_installed_checkout", lambda: None)
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)
        nested = repo / "docs" / "plans"
        nested.mkdir(parents=True)

        assert resolve_project_root(start=nested) == repo

    def test_a_worktree_git_file_is_a_repository_too(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A worktree's ``.git`` is a file, not a directory."""
        monkeypatch.setattr(cron_core, "_installed_checkout", lambda: None)
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / ".git").write_text("gitdir: /elsewhere/.git/worktrees/repo\n")

        assert resolve_project_root(start=repo) == repo

    def test_no_repository_above_the_anchor_resolves_to_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The result is either nothing, or a directory that really is one."""
        monkeypatch.setattr(cron_core, "_installed_checkout", lambda: None)
        plain = tmp_path / "plain"
        plain.mkdir()
        monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))

        resolved = resolve_project_root(start=plain)

        assert resolved != plain
        if resolved is not None:
            assert (resolved / ".git").exists()

    def test_the_cwd_is_the_default_anchor(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(cron_core, "_installed_checkout", lambda: None)
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)
        monkeypatch.chdir(repo)

        assert resolve_project_root() == repo.resolve()


class _DeleteFailingMCP(FakeMCP):
    async def delete(self, key: str) -> None:
        if key == REBUILD_LOCK_HOLDER_KEY:
            raise RuntimeError("release failed")
        await super().delete(key)


class _DeleteBuggyMCP(FakeMCP):
    async def delete(self, key: str) -> None:
        if key == REBUILD_LOCK_HOLDER_KEY:
            raise ZeroDivisionError("bug")
        await super().delete(key)


class TestLockReleaseFailure:
    @pytest.mark.asyncio
    async def test_release_failure_is_logged_and_does_not_mask_outcome(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = PlanIndexStore(_DeleteFailingMCP())
        rebuilder = PlanIndexRebuilder()

        with (
            caplog.at_level("WARNING"),
            patch(
                "mahavishnu.plan_index.cron_core.discover_records",
                return_value=_fake_records(),
            ),
        ):
            outcome = await run_rebuild_cycle(
                store, rebuilder, repo_root=Path("/tmp/fake")
            )

        assert outcome.success == 2
        assert outcome.entities_count == 2
        assert "could not release rebuild lock" in caplog.text

    @pytest.mark.asyncio
    async def test_unexpected_release_error_propagates(self) -> None:
        store = PlanIndexStore(_DeleteBuggyMCP())
        rebuilder = PlanIndexRebuilder()

        with (
            patch(
                "mahavishnu.plan_index.cron_core.discover_records",
                return_value=_fake_records(),
            ),
            pytest.raises(ZeroDivisionError),
        ):
            await run_rebuild_cycle(store, rebuilder, repo_root=Path("/tmp/fake"))
