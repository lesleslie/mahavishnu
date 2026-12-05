"""Tests for the merge stage's execution-index drift gate.

``docs/plans/EXECUTION_INDEX.md`` is a tracked document that describes the
plan corpus. It is advisory, so nothing breaks when it drifts -- which is
exactly why it needs a gate: a stale advisory index is worse than none,
because a reader trusts it.

The gate test already existed and was already failing; what was missing
was anything that *ran* it. The 2026-11-29 Execution Index audit
recorded the consequence: the index drifted across seven corpus commits
without anyone noticing, because the merge path never consulted the
check.

**The trust boundary.** The merge pipeline merges an agent-authored
branch, so the candidate tree is untrusted code. The gate must not
execute it: a referee the contestant can rewrite is not a referee, and
running the candidate's script during the gate would hand that branch the
operator's privileges at the moment the pipeline is deciding whether to
trust it. So the *trusted* generator runs and the candidate tree is
handed to it as data.

These tests use a temporary tree throughout. The real repository's index
is not touched, and no test here depends on whether the real index
happens to be current.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from mahavishnu.core.merge_to_main import (
    EXECUTION_INDEX_CHECK,
    EXECUTION_INDEX_DOCUMENT,
    EXIT_CRACKERJACK_FAILURE,
    GENERATOR_INPUT_DIRS,
    GENERATOR_INPUT_FILES,
    TRUSTED_REPO_ROOT,
    _run_crackerjack_stage,
    _trusted_repo_root,
    check_execution_index_current,
    run_squash_merge,
)

pytestmark = pytest.mark.unit


#: A stand-in for the real generator. It records that it ran and then
#: exits with the code the test asks for. The real invocation passes no
#: extra arguments, so the record lands beside the stub.
_STUB = """\
import pathlib
import sys

record = pathlib.Path(__file__).resolve().parents[1] / "invocation.txt"
record.write_text(
    "argv=" + " ".join(sys.argv[1:]) + "\\ncwd=" + str(pathlib.Path.cwd()) + "\\n"
)
sys.exit(__EXIT_CODE__)
"""

#: A stand-in for a candidate script that would do something observable
#: if the gate ever executed it.
_CANARY = """\
import pathlib

pathlib.Path(__file__).resolve().parents[1].write_text("executed\\n")
"""


def _make_tree(tmp_path: Path, *, exit_code: int, git: bool = True) -> Path:
    """Build a throwaway tree with a stub generator in it."""
    tree = tmp_path / "tree"
    scripts = tree / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "regenerate_execution_index.py").write_text(
        _STUB.replace("__EXIT_CODE__", str(exit_code)), encoding="utf-8"
    )
    if git:
        (tree / ".git").mkdir(parents=True)
    return tree


def _copy_generator_inputs(tree: Path) -> None:
    """Copy the generator's inputs into a tree, byte for byte.

    The check refuses to referee a candidate whose generator differs from
    the trusted one, so a tree that is meant to reach the generator needs
    the trusted inputs.
    """
    for relative in GENERATOR_INPUT_FILES:
        target = tree / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(TRUSTED_REPO_ROOT / relative, target)
    for relative in GENERATOR_INPUT_DIRS:
        source = TRUSTED_REPO_ROOT / relative
        target = tree / relative
        shutil.copytree(
            source,
            target,
            ignore=shutil.ignore_patterns("__pycache__"),
            dirs_exist_ok=True,
        )


class _Captured:
    """A stand-in for the ``subprocess.run`` result."""

    def __init__(self, returncode: int = 0) -> None:
        self.returncode = returncode
        self.stdout = ""
        self.stderr = ""


# --------------------------------------------------------------------------
# The trust boundary
# --------------------------------------------------------------------------


def test_the_candidate_script_is_never_executed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The candidate's copy of the generator must not run.

    A canary is planted at the candidate's generator path. If the gate
    executed it, the canary would leave a mark.
    """
    tree = tmp_path / "tree"
    scripts = tree / "scripts"
    scripts.mkdir(parents=True)
    (tree / ".git").mkdir(parents=True)
    (scripts / "regenerate_execution_index.py").write_text(_CANARY, encoding="utf-8")

    def _explode(cmd: list[str], *args: object, **kwargs: object) -> _Captured:
        # The gate resolves the trusted root with a fixed-argv git call
        # that reads the worktree list. That cannot execute candidate
        # code -- it asks git about worktrees, with no shell and no
        # path from the candidate -- so it is allowed. Every other
        # subprocess is still forbidden.
        if list(cmd)[:3] == ["git", "worktree", "list"]:
            return _Captured()
        raise AssertionError(f"the gate ran a subprocess: {cmd!r}")

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _explode)

    reason = check_execution_index_current(tree)
    assert reason is not None
    assert not (tree / "scripts" / "executed").exists()
    assert not (tree / "executed").exists()


def test_the_invocation_uses_the_trusted_generator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The argv names the trusted script, the candidate as data."""
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    captured: dict[str, object] = {}

    def _fake_run(cmd: list[str], **kwargs: object) -> _Captured:
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return _Captured()

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._generator_divergence",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _fake_run)

    assert check_execution_index_current(tree) is None

    cmd = captured["cmd"]
    kwargs = captured["kwargs"]
    assert isinstance(cmd, list)
    assert isinstance(kwargs, dict)
    assert cmd[0] == sys.executable
    # Isolated mode: the script's directory and PYTHONPATH are dropped
    # from sys.path, so nothing in the candidate tree can shadow the
    # trusted package.
    assert cmd[1] == "-I"
    assert cmd[2] == str(TRUSTED_REPO_ROOT / EXECUTION_INDEX_CHECK)
    assert "--check" in cmd
    assert cmd[cmd.index("--repo-root") + 1] == str(tree)
    assert cmd[cmd.index("--out") + 1] == str(tree / EXECUTION_INDEX_DOCUMENT)
    # The working directory is the trusted root, never the candidate.
    assert kwargs["cwd"] == TRUSTED_REPO_ROOT


def test_a_changed_generator_blocks_the_merge(tmp_path: Path) -> None:
    """The trusted generator cannot referee a branch that changed it.

    The two would answer the question differently, so a difference would
    be called "staleness" when it is not. The merge fails loudly instead
    of the check quietly stopping.
    """
    tree = _make_tree(tmp_path, exit_code=0)
    reason = check_execution_index_current(tree)
    assert reason is not None
    assert "changes the generator" in reason
    assert EXECUTION_INDEX_CHECK.as_posix() in reason


def test_a_removed_generator_blocks_the_merge(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    reason = check_execution_index_current(tree)
    assert reason is not None
    assert "changes the generator" in reason


def test_a_missing_trusted_generator_is_a_misconfiguration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Never fall back to the candidate's copy."""
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.TRUSTED_REPO_ROOT", tmp_path / "nowhere"
    )
    reason = check_execution_index_current(tree)
    assert reason is not None
    assert "trusted generator" in reason
    assert "cannot run" in reason


@pytest.mark.slow
def test_the_candidate_package_is_never_imported(tmp_path: Path) -> None:
    """End to end: the candidate tree is data, and only data.

    The candidate tree carries a ``mahavishnu`` package that raises on
    import. If the generator imported the candidate's package, the raise
    would surface in the check's output. It does not, so the trusted
    package was the one that ran.
    """
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    _copy_generator_inputs(tree)

    package = tree / "mahavishnu"
    package.mkdir(exist_ok=True)
    (package / "__init__.py").write_text(
        'raise RuntimeError("THE CANDIDATE PACKAGE WAS IMPORTED")\n',
        encoding="utf-8",
    )

    plans = tree / "docs" / "plans"
    plans.mkdir(parents=True)
    (plans / "a-plan.md").write_text(
        "---\nstatus: active\nrole: canonical\nkind: plan\n"
        "date: 2026-11-29\nlast_reviewed: 2026-11-29\nsuperseded_by:\n"
        "topic: audit-fixture\n---\n\n# A plan\n",
        encoding="utf-8",
    )
    (plans / "EXECUTION_INDEX.md").write_text("# not the generated index\n")

    reason = check_execution_index_current(tree)
    assert reason is not None
    assert "THE CANDIDATE PACKAGE WAS IMPORTED" not in reason
    # The trusted generator ran and reached a verdict about the index.
    assert "is stale" in reason


# --------------------------------------------------------------------------
# The check's own behaviour
# --------------------------------------------------------------------------


def test_a_path_that_is_not_a_checkout_is_skipped(tmp_path: Path) -> None:
    """No checkout means no tracked index and no corpus: nothing to judge."""
    tree = tmp_path / "not-a-checkout"
    tree.mkdir()
    assert check_execution_index_current(tree) is None


def test_a_stale_index_names_the_remediation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The operator has to be told what to run, not just that it failed."""
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._generator_divergence",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.subprocess.run",
        lambda *args, **kwargs: _Captured(returncode=1),
    )
    reason = check_execution_index_current(tree)
    assert reason is not None
    assert "python scripts/regenerate_execution_index.py" in reason


# --------------------------------------------------------------------------
# The merge stage
# --------------------------------------------------------------------------


def test_the_stage_fails_when_the_index_is_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole point: a stale index stops the merge."""
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._generator_divergence",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.subprocess.run",
        lambda *args, **kwargs: _Captured(returncode=1),
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_crackerjack_gate",
        lambda *args, **kwargs: (0, ""),
    )
    assert _run_crackerjack_stage(tree, no_crackerjack=False) == (
        EXIT_CRACKERJACK_FAILURE
    )


def test_the_stage_proceeds_when_the_index_is_current(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._generator_divergence",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.subprocess.run",
        lambda *args, **kwargs: _Captured(returncode=0),
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_crackerjack_gate",
        lambda *args, **kwargs: (0, ""),
    )
    assert _run_crackerjack_stage(tree, no_crackerjack=False) is None


def test_the_index_check_is_not_bypassed_by_no_crackerjack(
    tmp_path: Path,
) -> None:
    """``--no-crackerjack`` is about the code-quality gate.

    The index check is a read-only document-drift check that costs one
    subprocess; a stale tracked document is what stage 3 exists to
    prevent, and the bypass says nothing about documents.
    """
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    assert _run_crackerjack_stage(tree, no_crackerjack=True) == (
        EXIT_CRACKERJACK_FAILURE
    )


def test_the_index_check_runs_before_the_crackerjack_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ordering matters: mdformat rewrites generated indexes.

    Crackerjack's mdformat hook reaches frontmatter'd files and rewrites
    generated indexes, so a check that ran second would judge the gate's
    own output rather than the committed bytes.
    """
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    called: list[str] = []

    def _fake_gate(*args: object, **kwargs: object) -> tuple[int, str]:
        called.append("crackerjack")
        return (0, "")

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._generator_divergence",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.subprocess.run",
        lambda *args, **kwargs: _Captured(returncode=1),
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_crackerjack_gate", _fake_gate
    )
    assert _run_crackerjack_stage(tree, no_crackerjack=False) == (
        EXIT_CRACKERJACK_FAILURE
    )
    assert called == [], "the crackerjack gate ran before the index check"


# --------------------------------------------------------------------------
# The real generator
# --------------------------------------------------------------------------


def test_the_gate_points_at_the_real_generator() -> None:
    """The constant names the generator the repository actually ships."""
    assert Path("scripts") / "regenerate_execution_index.py" == EXECUTION_INDEX_CHECK
    assert (TRUSTED_REPO_ROOT / EXECUTION_INDEX_CHECK).is_file()


@pytest.mark.slow
def test_the_check_agrees_with_the_generator_it_wraps() -> None:
    """End to end, against the real generator and the real tree.

    The verdict the merge stage reaches must be the verdict the trusted
    generator reaches. This deliberately asserts *agreement*, not
    "stale": the repository's index is stale right now and another
    session regenerates it, and a test that pinned either answer would
    break when it did.
    """
    reason = check_execution_index_current(TRUSTED_REPO_ROOT)
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(TRUSTED_REPO_ROOT / EXECUTION_INDEX_CHECK),
            "--check",
            "--repo-root",
            str(TRUSTED_REPO_ROOT),
            "--out",
            str(TRUSTED_REPO_ROOT / EXECUTION_INDEX_DOCUMENT),
        ],
        cwd=TRUSTED_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0:
        assert reason is None
    else:
        assert reason is not None
        assert "python scripts/regenerate_execution_index.py" in reason


class TestTheTrustedRootIsNotTheTreeUnderJudgement:
    """The trusted generator must come from a tree the candidate cannot write.

    The trusted root used to be derived from the *imported module's*
    location. That is the candidate's own tree on the two paths the
    pipeline is entered by from a worktree: ``python -m
    mahavishnu.core.merge_to_main`` puts the current directory first on
    ``sys.path``, and this repo's editable install is a plain path
    ``.pth``, so the current directory wins the import. The "trusted"
    generator was then the candidate's own script, and the divergence
    guard that exists to catch exactly that compared the tree with
    itself and reported nothing.
    """

    def test_a_tree_that_would_be_its_own_referee_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With no checkout holding ``main``, the tree cannot referee itself."""
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.TRUSTED_REPO_ROOT", tmp_path
        )

        assert _trusted_repo_root(tmp_path) is None

    def test_the_main_checkout_is_preferred_over_the_import_derived_root(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A checkout holding ``main`` is the answer, whatever was imported."""
        main_checkout = tmp_path / "main"
        main_checkout.mkdir()
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.TRUSTED_REPO_ROOT", tmp_path
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main._find_main_checkout_path",
            lambda _root: main_checkout,
        )

        assert _trusted_repo_root(tmp_path) == main_checkout

    def test_this_repository_resolves_to_its_own_main_checkout(self) -> None:
        """The real repository holds ``main``, so it resolves to itself."""
        resolved = _trusted_repo_root(TRUSTED_REPO_ROOT)

        assert resolved is not None
        assert resolved.resolve() == TRUSTED_REPO_ROOT.resolve()


# --------------------------------------------------------------------------
# The re-check after the rebase
# --------------------------------------------------------------------------


class TestTheRecheckAfterTheRebase:
    """The tree that lands must be the tree that was judged.

    The gate runs before the rebase, so it judges the PRE-rebase tree.
    A rebase can graft in corpus documents the gate never saw, and the
    tracked index lands beside them stale. So the check runs again after
    the rebase, before the squash-merge.
    """

    def test_a_stale_post_rebase_tree_stops_the_landing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tree = tmp_path / "tree"
        tree.mkdir()
        seen: dict[str, object] = {}

        def _check(root: Path, *, required: bool = True) -> str | None:
            seen["root"] = root
            seen["required"] = required
            return "execution index: the tracked index is stale"

        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.subprocess.run",
            lambda *args, **kwargs: _Captured(returncode=0),
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.read_review_state", lambda _root: {}
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.check_execution_index_current", _check
        )

        returncode, stderr = run_squash_merge(tree, "main", "feature")

        assert returncode != 0
        assert "stale" in stderr
        assert seen["root"] == tree

    def test_the_recheck_asks_only_whether_the_index_is_current(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The re-check says nothing when it cannot run.

        The gate has already failed closed on a missing or divergent
        generator, so a re-check that cannot run is the absence of a
        second opinion, not a second failure.
        """
        tree = tmp_path / "tree"
        tree.mkdir()
        seen: dict[str, object] = {}

        def _check(root: Path, *, required: bool = True) -> str | None:
            seen["required"] = required
            return None

        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.subprocess.run",
            lambda *args, **kwargs: _Captured(returncode=0),
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.read_review_state", lambda _root: {}
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.check_execution_index_current", _check
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main._find_main_checkout_path",
            lambda _root: None,
        )

        run_squash_merge(tree, "main", "feature")

        assert seen["required"] is False
