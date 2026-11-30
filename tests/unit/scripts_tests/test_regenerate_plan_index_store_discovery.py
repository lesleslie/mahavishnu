"""Regression tests for the plan index generator's store discovery, its
tracked corpus, and its date-insensitive staleness check.

Three defects, all fixed in ``scripts/regenerate_plan_index.py``:

**Defect 1 — tooling directories were discovered as plan stores.** The
generator promoted any directory holding two or more ``.md`` files with
parseable frontmatter to a store. Agent definitions in ``.claude/agents/``
carry ``name:``/``description:``/``model:`` frontmatter, so promoting
them crossed the threshold and the directory became a thirteenth store.
The tracked index grew 64 rows, each rendering ``status``/``role`` as
``unknown``, and 15 of the 64 files were untracked — so a tracked
document came to depend on the machine it was generated on.

The fix is a rule about the SHAPE of the document, not about how many
files happen to be present: a directory counts as a store only when its
files carry plan-shaped frontmatter (both ``status:`` and ``role:``), and
a hidden directory is never a store. Raising the file-count threshold
would have been fragile — the next promotion flips it again.

**Defect 2 — ``--check`` went red at midnight.** The comparison included
the generator's own date stamp, so a calendar rollover was reported as
drift with no corpus change behind it.
``scripts/regenerate_execution_index.py`` already solved that with
``_normalize_dates``; the same normalisation is applied here, and the
per-document dates in the registry tables stay compared.

**Defect 3 — the corpus was the filesystem, not the tracked corpus.**
An untracked document in a store entered the rendered index and then
vanished in a clean clone, so the tracked artifact depended on the
machine it was generated on. The corpus is now what git tracks, read
through ``mahavishnu.plan_index.cron_core._git_tracked_paths`` — the
same machinery the execution index uses — and the store set is derived
from that same corpus.

The fixtures below are therefore real git repositories: a directory of
files that git does not track is not a corpus.
"""

from __future__ import annotations

import datetime
from pathlib import Path
import re
import subprocess

import pytest

from scripts.regenerate_plan_index import (
    _is_excluded,
    _is_plan_shaped,
    _load_yaml_module,
    _normalize_dates,
    discover_files,
    discover_stores,
    main,
    tracked_corpus,
)

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]


def _init_repo(root: Path) -> None:
    """Make ``root`` a git repository.

    The corpus is what git tracks, so a fixture that only writes files
    would hand the generator an empty corpus and make every assertion
    vacuous.
    """
    subprocess.run(
        ["git", "init", "-q"], cwd=root, check=True, capture_output=True
    )


def _stage(root: Path, *paths: str) -> None:
    """Stage ``paths`` (everything on disk when none is given).

    ``git add`` is enough: ``git ls-files`` reads the INDEX, so a staged
    file is tracked even though it was never committed. That is the same
    definition the generator uses.
    """
    subprocess.run(
        ["git", "add", "-A", *paths],
        cwd=root,
        check=True,
        capture_output=True,
    )


def _tracked(root: Path) -> frozenset[str]:
    """The tracked corpus of ``root``. It does NOT stage anything.

    Staging here would make every document tracked, and the tests that
    need an UNTRACKED document need the opposite.
    """
    return tracked_corpus(root)


def _plan_doc(title: str, date: str = "2026-09-10") -> str:
    """A document with plan-shaped frontmatter (status AND role)."""
    return (
        "---\n"
        "status: active\n"
        "role: implementation\n"
        f"date: {date}\n"
        "last_reviewed: 2026-09-10\n"
        "superseded_by: null\n"
        "topic: test-topic\n"
        "---\n"
        f"\n# {title}\n"
    )


def _agent_doc(name: str) -> str:
    """A document with agent-shaped frontmatter (no status, no role)."""
    return (
        "---\n"
        f"name: {name}\n"
        "description: An agent definition.\n"
        "model: sonnet\n"
        "tools:\n"
        "  - Read\n"
        "---\n"
        f"\n# {name}\n"
    )


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository with one real plan store and three look-alike dirs.

    - ``docs/plans/``       two plan documents — a genuine store.
    - ``.claude/agents/``   agent definitions — tooling, hidden.
    - ``tools/agents/``     agent definitions — tooling, NOT hidden, so it
      isolates the frontmatter-shape rule from the hidden-directory rule.
    - ``.hidden/plans/``    plan documents — hidden, so it isolates the
      hidden-directory rule from the frontmatter-shape rule.

    Every file is tracked: the corpus is what git tracks.
    """
    _write(tmp_path, "docs/plans/alpha.md", _plan_doc("Alpha"))
    _write(tmp_path, "docs/plans/beta.md", _plan_doc("Beta"))
    for index in range(3):
        _write(tmp_path, f".claude/agents/agent-{index}.md", _agent_doc(f"a{index}"))
    for index in range(3):
        _write(tmp_path, f"tools/agents/agent-{index}.md", _agent_doc(f"b{index}"))
    for index in range(3):
        _write(tmp_path, f".hidden/plans/plan-{index}.md", _plan_doc(f"H{index}"))
    _init_repo(tmp_path)
    _stage(tmp_path)
    return tmp_path


class TestStoreDiscovery:
    """A store is a directory of PLAN DOCUMENTS, not a directory of files."""

    def test_plan_directory_is_a_store(self, repo: Path) -> None:
        stores = discover_stores(repo, _load_yaml_module(), _tracked(repo))
        assert "docs/plans/" in stores

    def test_agent_directory_is_not_a_store(self, repo: Path) -> None:
        stores = discover_stores(repo, _load_yaml_module(), _tracked(repo))
        assert ".claude/agents/" not in stores

    def test_agent_directory_is_not_a_store_at_any_size(self, tmp_path: Path) -> None:
        """The rule is about the document's shape, not a file count.

        This is the property a threshold cannot give: however many agent
        definitions are promoted, the directory never becomes a store.
        """
        _init_repo(tmp_path)
        for index in range(200):
            _write(
                tmp_path, f".claude/agents/agent-{index}.md", _agent_doc(f"a{index}")
            )
        _stage(tmp_path)
        stores = discover_stores(tmp_path, _load_yaml_module(), _tracked(tmp_path))
        assert ".claude/agents/" not in stores

    def test_agent_shaped_directory_is_not_a_store_even_when_not_hidden(
        self, repo: Path
    ) -> None:
        """The shape rule is location-independent.

        ``tools/agents/`` is not hidden and holds three files with
        frontmatter, so the old rule promoted it. It is not a store now,
        because its frontmatter describes agents rather than plans.
        """
        stores = discover_stores(repo, _load_yaml_module(), _tracked(repo))
        assert "tools/agents/" not in stores

    def test_hidden_directory_is_not_a_store_even_with_plan_documents(
        self, repo: Path
    ) -> None:
        """The hidden-directory rule is independent of the shape rule.

        ``.hidden/plans/`` holds three genuine plan documents, so the
        shape rule alone would have promoted it. A hidden directory holds
        tooling or machine-local state, not documents a reader navigates
        to, so it is never a store.
        """
        stores = discover_stores(repo, _load_yaml_module(), _tracked(repo))
        assert ".hidden/plans/" not in stores

    def test_plan_shape_needs_both_status_and_role(self, tmp_path: Path) -> None:
        """A file with only one of the two keys is not plan-shaped."""
        yaml_module = _load_yaml_module()
        both = tmp_path / "both.md"
        both.write_text(_plan_doc("Both"), encoding="utf-8")
        only_status = tmp_path / "only-status.md"
        only_status.write_text(
            "---\nstatus: active\n---\n\n# Only status\n", encoding="utf-8"
        )
        only_role = tmp_path / "only-role.md"
        only_role.write_text(
            "---\nrole: canonical\n---\n\n# Only role\n", encoding="utf-8"
        )
        assert _is_plan_shaped(both, yaml_module) is True
        assert _is_plan_shaped(only_status, yaml_module) is False
        assert _is_plan_shaped(only_role, yaml_module) is False


class TestTrackedCorpus:
    """The corpus is what git tracks, not what is on disk."""

    def test_an_untracked_document_is_not_in_the_corpus(self, repo: Path) -> None:
        _write(repo, "docs/plans/untracked.md", _plan_doc("Untracked"))
        corpus = _tracked(repo)
        assert "docs/plans/untracked.md" not in corpus
        assert "docs/plans/alpha.md" in corpus

    def test_an_untracked_document_does_not_reach_the_index(self, repo: Path) -> None:
        """The requirement, end to end: the rendered index links the
        tracked document and does not link the untracked one."""
        _write(repo, "docs/plans/untracked.md", _plan_doc("Untracked"))
        index = repo / "docs" / "plans" / "PLAN_INDEX.md"
        assert main(["--repo-root", str(repo), "--out", str(index)]) == 0
        rendered = index.read_text(encoding="utf-8")
        assert "docs/plans/alpha.md" in rendered
        assert "docs/plans/untracked.md" not in rendered

    def test_a_store_needs_two_tracked_plan_documents(self, repo: Path) -> None:
        """The store set comes from the tracked corpus too.

        ``docs/solo/`` holds one tracked plan document and one untracked
        one. On the filesystem it looked like a store; on the tracked
        corpus it is not, because only one of its documents exists in a
        clean clone.
        """
        _write(repo, "docs/solo/tracked.md", _plan_doc("Tracked"))
        _write(repo, "docs/solo/untracked.md", _plan_doc("Untracked"))
        _stage(repo, "docs/solo/tracked.md")
        stores = discover_stores(repo, _load_yaml_module(), _tracked(repo))
        assert "docs/solo/" not in stores

    def test_the_corpus_is_empty_when_git_cannot_answer(self, tmp_path: Path) -> None:
        """Not a git repository: the corpus is empty, and the reason is
        logged. It is never silently the filesystem."""
        _write(tmp_path, "docs/plans/alpha.md", _plan_doc("Alpha"))
        _write(tmp_path, "docs/plans/beta.md", _plan_doc("Beta"))
        assert tracked_corpus(tmp_path) == frozenset()
        stores = discover_stores(tmp_path, _load_yaml_module(), tracked_corpus(tmp_path))
        assert stores == []


class TestHiddenDirectoryExclusion:
    """A file under a hidden directory is never indexed."""

    def test_hidden_segment_excludes_the_file(self) -> None:
        assert _is_excluded(".claude/agents/agent.md") is True
        assert _is_excluded("docs/plans/.wip/plan.md") is True

    def test_ordinary_path_is_not_excluded(self) -> None:
        assert _is_excluded("docs/plans/alpha.md") is False

    def test_hidden_files_are_absent_from_a_store(self, repo: Path) -> None:
        """A parent store recurses into subdirectories; a hidden one is
        still excluded, so its documents never reach the index."""
        _write(repo, "docs/plans/.wip/plan.md", _plan_doc("Hidden"))
        tracked = _tracked(repo)
        files = discover_files(repo, "docs/plans/", tracked=tracked)
        rels = {rel for _abs, rel in files}
        assert "docs/plans/alpha.md" in rels
        assert "docs/plans/.wip/plan.md" not in rels


class TestDateInsensitiveCheck:
    """`--check` measures the document, not the day it was written."""

    def test_normalize_dates_blanks_the_generator_stamps(self) -> None:
        text = (
            "---\n"
            "date: 2026-11-30\n"
            "last_reviewed: 2026-11-30\n"
            "---\n"
            "\n"
            "**Date:** 2026-11-30\n"
            "**Last regenerated:** 2026-11-30\n"
            "\n"
            "Last regenerated: 2026-11-30.\n"
            "\n"
            "| Path | Date | Status |\n"
            "|---|---|---|\n"
            "| `a.md` | 2026-11-30 | `active` |\n"
        )
        normalised = _normalize_dates(text)
        assert "date: <normalised>" in normalised
        assert "last_reviewed: <normalised>" in normalised
        assert "**Date:** <normalised>" in normalised
        assert "**Last regenerated:** <normalised>" in normalised
        assert "Last regenerated: <normalised>" in normalised
        # The date in a registry row is corpus content, not a stamp.
        assert "| `a.md` | 2026-11-30 | `active` |" in normalised

    def test_normalize_dates_keeps_the_corpus_dates(self) -> None:
        """The per-document dates in the registry tables are corpus
        content, and a change to one of them IS drift."""
        text = "| `a.md` | 2026-11-30 | `active` |\n"
        assert _normalize_dates(text) == text

    def test_check_is_insensitive_to_the_date_stamp(self, repo: Path) -> None:
        """Roll the stamps forward one day: `--check` must still pass.

        The stamp is read back from the generated file and rolled with
        date arithmetic, so the test does not depend on which day it
        runs.
        """
        index = repo / "docs" / "plans" / "PLAN_INDEX.md"
        assert main(["--repo-root", str(repo), "--out", str(index)]) == 0

        text = index.read_text(encoding="utf-8")
        stamp = re.search(r"^date:\s*(\d{4}-\d{2}-\d{2})\s*$", text, re.MULTILINE)
        assert stamp is not None
        today = stamp.group(1)
        tomorrow = (
            datetime.date.fromisoformat(today) + datetime.timedelta(days=1)
        ).isoformat()

        rolled = text
        for pattern in (
            r"^(date|last_reviewed):.*$",
            r"^\*\*(Date|Last regenerated):\*\*.*$",
            r"^Last regenerated:.*$",
        ):
            rolled = re.sub(
                pattern,
                lambda m: m.group(0).replace(today, tomorrow),
                rolled,
                flags=re.MULTILINE,
            )
        assert tomorrow in rolled
        assert rolled != text

        rolled_path = repo.parent / "ROLLED.md"
        rolled_path.write_text(rolled, encoding="utf-8")
        assert (
            main(["--repo-root", str(repo), "--check", "--out", str(rolled_path)]) == 0
        )

    def test_check_still_detects_a_corpus_date_change(self, repo: Path) -> None:
        """A document's own date moving is a corpus change, and drift."""
        index = repo / "docs" / "plans" / "PLAN_INDEX.md"
        assert main(["--repo-root", str(repo), "--out", str(index)]) == 0
        _write(repo, "docs/plans/alpha.md", _plan_doc("Alpha", date="2026-09-11"))
        assert main(["--repo-root", str(repo), "--check", "--out", str(index)]) == 1

    def test_check_still_detects_content_drift(self, repo: Path) -> None:
        index = repo / "docs" / "plans" / "PLAN_INDEX.md"
        assert main(["--repo-root", str(repo), "--out", str(index)]) == 0
        _write(repo, "docs/plans/alpha.md", _plan_doc("Renamed"))
        assert main(["--repo-root", str(repo), "--check", "--out", str(index)]) == 1


class TestLiveRepository:
    """Guards the real corpus, not a fixture."""

    def test_agent_directory_is_not_a_store(self) -> None:
        stores = discover_stores(REPO_ROOT, _load_yaml_module(), tracked_corpus(REPO_ROOT))
        assert ".claude/agents/" not in stores

    def test_real_stores_are_still_discovered(self) -> None:
        stores = discover_stores(REPO_ROOT, _load_yaml_module(), tracked_corpus(REPO_ROOT))
        for expected in ("docs/plans/", "docs/decisions/", "docs/adr/", "docs/specs/"):
            assert expected in stores

    def test_no_discovered_store_holds_a_hidden_path(self) -> None:
        yaml_module = _load_yaml_module()
        tracked = tracked_corpus(REPO_ROOT)
        stores = discover_stores(REPO_ROOT, yaml_module, tracked)
        store_set = set(stores)
        for store in stores:
            skip = frozenset(s for s in store_set if s != store and s.startswith(store))
            for _abs, rel in discover_files(
                REPO_ROOT, store, skip_deeper_stores=skip, tracked=tracked
            ):
                assert not any(segment.startswith(".") for segment in rel.split("/")), (
                    f"hidden path reached the index: {rel}"
                )

    def test_the_live_corpus_holds_no_untracked_document(self) -> None:
        """Every document the live index links is one git tracks.

        The requirement the index exists to satisfy: a clean clone
        renders the same document.
        """
        index = REPO_ROOT / "docs" / "plans" / "PLAN_INDEX.md"
        linked = set(re.findall(r"`(docs/[A-Za-z0-9_./-]+\.md)`", index.read_text()))
        tracked = tracked_corpus(REPO_ROOT)
        untracked = sorted(path for path in linked if path not in tracked)
        assert untracked == [], (
            "PLAN_INDEX.md links documents git does not track: "
            + ", ".join(untracked)
        )
