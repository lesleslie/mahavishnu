"""Tests for the execution-index generator.

The generator is the only thing that writes the tracked document, and
``--check`` is the gate that keeps it honest. So the tests are about
three things: that it writes a document, that it notices when the
document has drifted, and that two runs of the same corpus produce the
same bytes.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING, Any

from mahavishnu.plan_execution_index.surfaces import SurfaceCatalog

if TYPE_CHECKING:
    import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "regenerate_execution_index.py"
TRACKED = REPO_ROOT / "docs" / "plans" / "EXECUTION_INDEX.md"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )


def _checkout_named(directory_name: str, parent: Path) -> Path:
    """A copy of the repository's corpus, under a chosen directory name.

    The corpus and the package metadata are copied: the generator reads
    the corpus from the repository root it is given, and takes the
    repository's name from its ``pyproject.toml``.

    The repository's **skills** are copied too, because the index names
    them: the surface catalogue is read from the repository's own
    ``.claude/skills``, so a checkout without them renders a different
    document -- and the difference would have nothing to do with the
    checkout's name.

    The copy is a **git repository with its files staged**, because the
    corpus is what git tracks. An untracked file is not in the corpus,
    so a checkout whose files were never added would rank nothing at
    all.

    The copy carries the same **git remote**, because the plan ids are
    scoped by it: without one, the ids fall back to a local hash and
    the document would differ for a reason that has nothing to do with
    the checkout's name. A repository with no remote falls back on both
    sides, so the copy needs no git at all in that case.
    """
    checkout = parent / directory_name
    (checkout / "docs").mkdir(parents=True)
    for corpus_dir in ("plans", "specs"):
        shutil.copytree(REPO_ROOT / "docs" / corpus_dir, checkout / "docs" / corpus_dir)
    shutil.copyfile(REPO_ROOT / "pyproject.toml", checkout / "pyproject.toml")
    skills = REPO_ROOT / ".claude" / "skills"
    if skills.is_dir():
        shutil.copytree(skills, checkout / ".claude" / "skills")
    remote = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    subprocess.run(["git", "init", "-q"], cwd=checkout, check=True)
    if remote:
        subprocess.run(
            ["git", "remote", "add", "origin", remote], cwd=checkout, check=True
        )
    subprocess.run(["git", "add", "-A"], cwd=checkout, check=True)
    return checkout


def _load_generator() -> Any:
    """Import the generator by path -- it lives in scripts/, not the package."""
    spec = importlib.util.spec_from_file_location("regenerate_execution_index", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["regenerate_execution_index"] = module
    spec.loader.exec_module(module)
    return module


generator = _load_generator()


class TestGenerator:
    def test_generator_exists(self) -> None:
        assert SCRIPT.is_file()

    def test_check_passes_on_a_clean_tree(self) -> None:
        result = _run("--check")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "execution index is current" in result.stdout

    def test_check_fails_when_the_index_is_stale(self, tmp_path: Path) -> None:
        """The Review Focus case: the corpus changed under us."""
        stale = tmp_path / "EXECUTION_INDEX.md"
        stale.write_text("stale\n", encoding="utf-8")
        result = _run("--check", "--out", str(stale))
        assert result.returncode == 1
        assert "stale" in (result.stdout + result.stderr).lower()

    def test_generator_writes_a_document(self, tmp_path: Path) -> None:
        out = tmp_path / "EXECUTION_INDEX.md"
        result = _run("--out", str(out))
        assert result.returncode == 0, result.stdout + result.stderr
        assert out.is_file()
        assert out.read_text(encoding="utf-8").startswith("---\n")

    def test_the_write_names_the_counts(self, tmp_path: Path) -> None:
        out = tmp_path / "EXECUTION_INDEX.md"
        result = _run("--out", str(out))
        assert result.returncode == 0, result.stdout + result.stderr
        assert "plans" in result.stdout
        assert "bundles" in result.stdout


class TestDeterminism:
    def test_two_runs_are_byte_identical(self, tmp_path: Path) -> None:
        """The document is a pure function of the corpus.

        Two runs are compared with the SAME date normalisation the
        generator's own ``--check`` uses, and the test asserts that the
        normalisation is applied -- without which the property would
        only be true within one calendar day.
        """
        first = tmp_path / "first.md"
        second = tmp_path / "second.md"
        assert _run("--out", str(first)).returncode == 0
        assert _run("--out", str(second)).returncode == 0

        normalised_first = _normalize_dates(first.read_text(encoding="utf-8"))
        normalised_second = _normalize_dates(second.read_text(encoding="utf-8"))

        assert normalised_first == normalised_second
        # The normalisation is applied, not vacuous: the raw texts differ
        # only in the date fields, and the dates are what it blanks.
        assert _DATE_LINE_RE.search(first.read_text(encoding="utf-8")) is not None

    def test_the_check_accepts_a_document_written_yesterday(
        self, tmp_path: Path
    ) -> None:
        """A calendar rollover is not staleness."""
        out = tmp_path / "EXECUTION_INDEX.md"
        assert _run("--out", str(out)).returncode == 0
        text = out.read_text(encoding="utf-8")
        aged = text.replace("date: ", "date: 1999-01-01 # ", 1)
        aged = aged.replace("last_reviewed: ", "last_reviewed: 1999-01-01 # ", 1)
        out.write_text(aged, encoding="utf-8")
        result = _run("--check", "--out", str(out))
        assert result.returncode == 0, result.stdout + result.stderr


class TestTheRepositoryName:
    def test_the_tracked_index_is_current_from_any_checkout_name(
        self, tmp_path: Path
    ) -> None:
        """The tracked document must not depend on where it was generated.

        The bundle ids, the blocker resolution and the rendered reasons
        are all keyed by repository name, and the name is written into
        the document. A name taken from the checkout's *directory* would
        make a worktree -- or any clone under another name -- render a
        different document, and the gate would report staleness that no
        corpus change caused.
        """
        checkout = _checkout_named("some-other-name", tmp_path)
        out = tmp_path / "rendered.md"
        result = _run("--out", str(out), "--repo-root", str(checkout))
        assert result.returncode == 0, result.stdout + result.stderr
        rendered = out.read_text(encoding="utf-8")
        # The checkout's directory name is nowhere in the document.
        assert "some-other-name" not in rendered
        # And the document is the tracked one, byte for byte.
        assert _normalize_dates(rendered) == _normalize_dates(
            TRACKED.read_text(encoding="utf-8")
        )

    def test_the_repository_name_is_the_package_name(self, tmp_path: Path) -> None:
        """The name comes from ``pyproject.toml``, not from the directory."""
        checkout = tmp_path / "some-other-name"
        checkout.mkdir()
        (checkout / "pyproject.toml").write_text(
            '[project]\nname = "mahavishnu"\n', encoding="utf-8"
        )
        assert generator._canonical_repo_name(checkout) == "mahavishnu"

    def test_a_checkout_without_a_pyproject_falls_back_to_its_directory(
        self, tmp_path: Path
    ) -> None:
        checkout = tmp_path / "some-other-name"
        checkout.mkdir()
        assert generator._canonical_repo_name(checkout) == "some-other-name"

    def test_a_malformed_pyproject_falls_back_to_its_directory(
        self, tmp_path: Path
    ) -> None:
        checkout = tmp_path / "some-other-name"
        checkout.mkdir()
        (checkout / "pyproject.toml").write_text(
            "not = [valid toml\n", encoding="utf-8"
        )
        assert generator._canonical_repo_name(checkout) == "some-other-name"


class TestTheFleetView:
    def test_the_fleet_view_refuses_the_tracked_path(self) -> None:
        """A fleet index differs per machine, so it cannot be tracked."""
        result = _run("--all-repos", "--out", str(TRACKED))
        assert result.returncode != 0
        output = result.stdout + result.stderr
        assert "EXECUTION_INDEX.md" in output
        assert "fleet" in output.lower()

    def test_the_refusal_comes_before_the_manifest_is_read(self, tmp_path: Path) -> None:
        """The refusal is the message the operator needs to read.

        The manifest is gitignored, so a clean clone has none. Reading
        it first would report "no repositories found" instead of the
        refusal -- which names the path the operator should write to.
        """
        result = _run(
            "--all-repos",
            "--out",
            str(TRACKED),
            "--manifest",
            str(tmp_path / "absent.yaml"),
        )
        assert result.returncode == 2
        assert "fleet" in result.stderr.lower()
        assert "no repositories found" not in result.stderr

    def test_the_fleet_view_writes_where_it_is_asked(self, tmp_path: Path) -> None:
        """A named subset of the manifest, written where the operator asks.

        The subset is named rather than "every repository" so that the
        test does not depend on every sibling repository's corpus being
        clean -- one unreadable document in one sibling fails the whole
        fleet view, which is the strict behaviour, but it is not this
        test's subject.
        """
        out = tmp_path / "fleet.md"
        result = _run("--repos", "mahavishnu", "--out", str(out))
        assert result.returncode == 0, result.stdout + result.stderr
        assert out.is_file()
        assert out.read_text(encoding="utf-8").startswith("---\n")

    def test_an_unknown_repo_name_is_misconfigured(self) -> None:
        result = _run("--repos", "no-such-repository", "--out", "/tmp/never.md")
        assert result.returncode == 2
        assert "no-such-repository" in result.stdout + result.stderr

    def test_a_repository_named_two_things_is_misconfigured(
        self, tmp_path: Path
    ) -> None:
        """The corpus namespace has to be the same in both places.

        The manifest's name is the namespace the fleet view keys the
        corpus by, and the ``pyproject.toml`` name is the namespace the
        single-repository view keys it by. If the two disagree then one
        repository has two names, and a cross-repository target
        resolves against one of them -- so the fleet view and the
        tracked view would disagree about the same corpus. The
        disagreement is loud rather than a coin toss.
        """
        repo = tmp_path / "fake-repo"
        repo.mkdir()
        (repo / "pyproject.toml").write_text(
            '[project]\nname = "a-different-name"\n', encoding="utf-8"
        )
        manifest = tmp_path / "ecosystem.yaml"
        manifest.write_text(
            "repos:\n"
            "- name: fake-repo\n"
            f"  path: {repo}\n",
            encoding="utf-8",
        )
        result = _run(
            "--repos",
            "fake-repo",
            "--out",
            str(tmp_path / "out.md"),
            "--manifest",
            str(manifest),
        )
        assert result.returncode == 2
        assert "a-different-name" in result.stdout + result.stderr
        assert "fake-repo" in result.stdout + result.stderr


class TestTheCorpusIsStrict:
    """A document the index cannot read is a loud failure.

    The audit's finding was that a plan with no frontmatter, or with
    the unfilled ``status: <built|wired|adopted>`` placeholder, was
    dropped silently: the ranking was smaller and nothing said so. The
    scope layer's ``scope_or_raise`` is the strict form, and the
    generator has to honour it.
    """

    def _record(self, **overrides: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "plan_id": "d" * 32,
            "path": "docs/plans/broken.md",
            "title": "Broken",
            "status": "active",
            "role": "implementation",
            "kind": "plan",
            "topic": "t",
            "date": "2026-11-23",
            "last_reviewed": "2026-11-23",
            "blocks_on": [],
            "sha": "0" * 40,
            "repo": "mahavishnu",
            "updated_at_ms": 0,
            "requirements": [],
            "related_plans": [],
        }
        base.update(overrides)
        return base

    def test_an_unmapped_status_makes_the_generator_exit_two(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Exit 2 -- the script's "misconfigured" code -- and it names the
        document, so the operator knows what to fix.
        """
        monkeypatch.setattr(
            generator,
            "_records",
            lambda root: [self._record(status="<built|wired|adopted>")],
        )
        out = tmp_path / "out.md"
        assert generator.main(["--out", str(out)]) == 2
        assert "broken.md" in capsys.readouterr().err
        assert not out.exists()

    def test_a_document_with_no_status_at_all_is_also_a_failure(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setattr(
            generator,
            "_records",
            lambda root: [self._record(status="")],
        )
        out = tmp_path / "out.md"
        assert generator.main(["--out", str(out)]) == 2
        assert "broken.md" in capsys.readouterr().err


class TestTheCorpusCarriesItsRoots:
    """The resolver needs the disk to tell a typo from a superseded plan.

    A dangling ``blocks_on`` that names a plan document of the same
    repository -- and that exists nowhere, not even as an archived copy
    -- is a BROKEN reference, a defect to escalate. Without the
    repository roots the corpus cannot answer, and the reference reads
    MISSING: "superseded", which un-blocks the dependent for the wrong
    reason.
    """

    def test_a_dangling_reference_reads_broken_not_missing(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        repo_root = tmp_path / "repo"
        (repo_root / "docs" / "plans").mkdir(parents=True)
        record = {
            "plan_id": "d" * 32,
            "path": "docs/plans/p1.md",
            "title": "P1",
            "status": "active",
            "role": "implementation",
            "kind": "plan",
            "topic": "t",
            "date": "2026-11-23",
            "last_reviewed": "2026-11-23",
            "blocks_on": ["docs/plans/typo.md"],
            "sha": "0" * 40,
            "repo": "mahavishnu",
            "updated_at_ms": 0,
            "requirements": [],
            "related_plans": [],
        }
        monkeypatch.setattr(generator, "_records", lambda root: [record])
        monkeypatch.setattr(
            generator,
            "build_surface_catalog",
            lambda project_root=None: SurfaceCatalog(
                pools=(),
                engines=(),
                skills=(),
                agents=(),
                tools=(),
            ),
        )
        out = tmp_path / "out.md"
        code = generator.main(
            ["--out", str(out), "--repo-root", str(repo_root)],
        )
        assert code == 0
        rendered = out.read_text(encoding="utf-8")
        assert "blocker:broken:docs/plans/typo.md" in rendered
        assert "blocker:missing:docs/plans/typo.md" not in rendered


class TestTheCorpusIsWhatGitTracks:
    """An untracked local draft must not enter the tracked document.

    The document is tracked, so a document that depends on which drafts
    happen to be sitting in someone's working tree is a document that
    differs per machine -- and ``--check`` would report staleness that
    no corpus change caused.
    """

    def test_an_untracked_draft_does_not_enter_the_document(
        self,
        tmp_path: Path,
    ) -> None:
        repo_root = tmp_path / "repo"
        (repo_root / "docs" / "plans").mkdir(parents=True)
        _write_plan(repo_root / "docs" / "plans" / "tracked.md", "Tracked")
        subprocess.run(["git", "init", "-q"], cwd=repo_root, check=True)
        subprocess.run(["git", "add", "-A"], cwd=repo_root, check=True)
        _write_plan(repo_root / "docs" / "plans" / "draft.md", "Draft")

        out = tmp_path / "out.md"
        result = _run("--out", str(out), "--repo-root", str(repo_root))
        assert result.returncode == 0, result.stdout + result.stderr
        rendered = out.read_text(encoding="utf-8")
        assert "Tracked" in rendered
        assert "Draft" not in rendered


def _write_plan(path: Path, title: str) -> None:
    """A minimal, in-scope plan document."""
    path.write_text(
        "---\n"
        "status: active\n"
        "role: implementation\n"
        "kind: plan\n"
        "date: 2026-11-23\n"
        "last_reviewed: 2026-11-23\n"
        "topic: t\n"
        f'title: "{title}"\n'
        "---\n"
        "\n"
        f"# {title}\n",
        encoding="utf-8",
    )


def _normalize_dates(text: str) -> str:
    """The document with its two date fields blanked."""
    return _DATE_LINE_RE.sub(
        lambda match: f"{match.group('field')}: <normalised>", text
    )


_DATE_LINE_RE = re.compile(
    r"^(?P<field>date|last_reviewed):.*$",
    re.MULTILINE,
)
