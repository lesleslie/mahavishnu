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
    EXECUTION_INDEX_CHECK_TIMEOUT,
    EXECUTION_INDEX_CHECK_UNJUDGEABLE,
    EXECUTION_INDEX_DOCUMENT,
    EXECUTION_INDEX_PROBE_TIMEOUT,
    EXIT_CRACKERJACK_FAILURE,
    GENERATOR_INPUT_DIRS,
    GENERATOR_INPUT_FILES,
    TRUSTED_REPO_ROOT,
    _candidate_tracks_execution_index,
    _repository_tracks_execution_index,
    _resolve_local_branch,
    _run_crackerjack_stage,
    _target_ref,
    _tracks_execution_index,
    _trusted_repo_root,
    check_execution_index_current,
    run_pipeline_detailed,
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


def _tracked_probe() -> _Captured:
    """An applicability probe answering "this repository tracks the index"."""
    result = _Captured(returncode=0)
    result.stdout = f"{EXECUTION_INDEX_DOCUMENT.as_posix()}\n"
    return result


def _untracked_probe() -> _Captured:
    """An applicability probe answering "this repository tracks no index".

    ``ls-tree`` exits 0 for an absent path and prints nothing, so empty
    stdout *is* the answer. A non-zero exit would mean something else
    entirely -- that the root could not be read -- which must fail the
    check rather than skip it.
    """
    return _Captured(returncode=0)


def _is_applicability_probe(cmd: list[str]) -> bool:
    """The applicability probe, by shape *and* by ref.

    Matching any ``ls-tree`` would let a probe pointed at the wrong ref
    pass these tests unnoticed, and the ref is exactly what carries the
    anti-skip property: it must name a branch of the repository, so
    that the candidate's ephemeral branch cannot move it. The target's
    name is not fixed -- the merge base is operator-overridable -- so
    the ref is matched by what it *is*, not by what it spells today.
    """
    if list(cmd)[:2] != ["git", "-C"] or "ls-tree" not in cmd:
        return False
    return "HEAD" in cmd or any(
        ref.startswith(("refs/heads/", "refs/remotes/")) for ref in cmd
    )


def _patch_applicable(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settle applicability, so a test can reach the branch it is about.

    Throwaway trees here carry a plain ``.git`` directory, which a real
    git probe cannot answer at all -- so without this the check fails
    closed on applicability and never reaches the generator, divergence or
    trust-boundary behaviour these tests exist to pin.
    """
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._repository_tracks_execution_index",
        lambda _root, _base: True,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._candidate_tracks_execution_index",
        lambda _root: True,
    )


def _stale_generator_in_an_applicable_repo(
    cmd: list[str], *args: object, **kwargs: object
) -> _Captured:
    """A generator reporting staleness, in a repository that applies.

    The applicability probe and the generator invocation are two
    different subprocesses. A fake that answers "stale" to everything
    would also answer "this repository tracks no index", and the check
    would skip rather than judge -- so the probe is answered separately.
    """
    if _is_applicability_probe(cmd):
        return _tracked_probe()
    return _Captured(returncode=1)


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
        # The applicability probe asks git whether refs/heads/main in the
        # candidate's own repository tracks the index. It is a fixed-argv
        # tree read against a ref the branch cannot move, so it cannot
        # execute candidate code either.
        if _is_applicability_probe(cmd):
            return _tracked_probe()
        raise AssertionError(f"the gate ran a subprocess: {cmd!r}")

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _explode)

    reason = check_execution_index_current(tree, "main")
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
        if _is_applicability_probe(cmd):
            return _tracked_probe()
        return _Captured()

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._generator_divergence",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _fake_run)

    assert check_execution_index_current(tree, "main") is None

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


def test_a_changed_generator_blocks_the_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The trusted generator cannot referee a branch that changed it.

    The two would answer the question differently, so a difference would
    be called "staleness" when it is not. The merge fails loudly instead
    of the check quietly stopping.
    """
    _patch_applicable(monkeypatch)
    tree = _make_tree(tmp_path, exit_code=0)
    reason = check_execution_index_current(tree, "main")
    assert reason is not None
    assert "changes the generator" in reason
    assert EXECUTION_INDEX_CHECK.as_posix() in reason


def test_a_removed_generator_blocks_the_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_applicable(monkeypatch)
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    reason = check_execution_index_current(tree, "main")
    assert reason is not None
    assert "changes the generator" in reason


def test_a_missing_trusted_generator_is_a_misconfiguration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Never fall back to the candidate's copy.

    The trusted root has to be a real repository that tracks the index on
    ``refs/heads/main`` and ships no generator. A root that cannot be read
    at all now stops earlier, at the applicability probe, so pointing this
    test at a nonexistent path would leave the branch it names -- the
    trust boundary itself -- with nothing that fails if it regresses.
    """
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    trusted = _make_real_repo(tmp_path / "trusted", track_index=True)
    assert not (trusted / EXECUTION_INDEX_CHECK).exists()

    _patch_applicable(monkeypatch)
    monkeypatch.setattr("mahavishnu.core.merge_to_main.TRUSTED_REPO_ROOT", trusted)
    reason = check_execution_index_current(tree, "main")
    assert reason is not None
    assert "trusted generator" in reason
    assert "cannot run" in reason


@pytest.mark.slow
def test_the_candidate_package_is_never_imported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End to end: the candidate tree is data, and only data.

    The candidate tree carries a ``mahavishnu`` package that raises on
    import. If the generator imported the candidate's package, the raise
    would surface in the check's output. It does not, so the trusted
    package was the one that ran.
    """
    _patch_applicable(monkeypatch)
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

    reason = check_execution_index_current(tree, "main")
    assert reason is not None
    assert "THE CANDIDATE PACKAGE WAS IMPORTED" not in reason
    # The trusted generator ran and reached a verdict. The fixture's
    # bare ``.git`` directory is not a repository, so git cannot list the
    # tracked corpus and the generator refuses to judge it (exit 2) --
    # which the gate reports as "cannot be judged", not as "stale".
    assert "cannot be judged" in reason


# --------------------------------------------------------------------------
# The check's own behaviour
# --------------------------------------------------------------------------


def test_a_path_that_is_not_a_checkout_is_skipped(tmp_path: Path) -> None:
    """No checkout means no tracked index and no corpus: nothing to judge."""
    tree = tmp_path / "not-a-checkout"
    tree.mkdir()
    assert check_execution_index_current(tree, "main") is None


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
        _stale_generator_in_an_applicable_repo,
    )
    reason = check_execution_index_current(tree, "main")
    assert reason is not None
    assert "python scripts/regenerate_execution_index.py" in reason


def test_a_corpus_the_generator_cannot_judge_is_not_called_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exit 2 means "incomplete corpus", and regenerating cannot fix that.

    The generator aborts the same way on a write, so telling the operator
    to regenerate would send them in a circle. The reason carries the
    generator's own message, which names the document.
    """
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._generator_divergence",
        lambda *args, **kwargs: [],
    )

    def generator(cmd: list[str], *args: object, **kwargs: object) -> _Captured:
        if _is_applicability_probe(cmd):
            return _tracked_probe()
        result = _Captured(returncode=EXECUTION_INDEX_CHECK_UNJUDGEABLE)
        result.stderr = (
            "the corpus could not be read: tracked by git but absent from the "
            "worktree: repo/docs/plans/gone.md. The index was NOT written.\n"
        )
        return result

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", generator)
    reason = check_execution_index_current(tree, "main")
    assert reason is not None
    assert "cannot be judged" in reason
    assert "repo/docs/plans/gone.md" in reason
    assert "is stale" not in reason
    assert "python scripts/regenerate_execution_index.py" not in reason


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
        _stale_generator_in_an_applicable_repo,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_crackerjack_gate",
        lambda *args, **kwargs: (0, ""),
    )
    rc, reason = _run_crackerjack_stage(tree, "main", no_crackerjack=False)
    assert rc == EXIT_CRACKERJACK_FAILURE
    assert reason is not None
    assert "execution index" in reason, (
        "the failure reason did not travel with the exit code"
    )


def test_the_pipeline_carries_the_index_failure_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reason travels with the outcome, not only to stderr.

    The MCP surface is the caller that matters: it gets the exit code
    and the outcome and never sees the console. A stale execution
    index is the failure this stage exists to catch, and its reason
    names the remediation -- so without the reason in the outcome the
    caller sees "exit 2", which is the same answer it gets for every
    other gate failure, and cannot tell a stale document from a lint
    error.
    """
    tree = tmp_path / "tree"
    tree.mkdir()
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._run_review_stage",
        lambda *args, **kwargs: (None, None, None),
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.check_execution_index_current",
        lambda _root, _base: (
            "execution index: docs/plans/EXECUTION_INDEX.md is stale. "
            "Run python scripts/regenerate_execution_index.py"
        ),
    )

    outcome = run_pipeline_detailed(tree, base="main")

    assert outcome["exit_code"] == EXIT_CRACKERJACK_FAILURE
    assert outcome["reason"] is not None
    assert "is stale" in outcome["reason"]
    assert "regenerate_execution_index.py" in outcome["reason"]


def test_the_stage_proceeds_when_the_index_is_current(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    ran: list[list[str]] = []

    def _fake_run(cmd: list[str], *args: object, **kwargs: object) -> _Captured:
        if _is_applicability_probe(cmd):
            return _tracked_probe()
        ran.append(list(cmd))
        return _Captured(returncode=0)

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._generator_divergence",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _fake_run)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_crackerjack_gate",
        lambda *args, **kwargs: (0, ""),
    )
    assert _run_crackerjack_stage(tree, "main", no_crackerjack=False) == (
        None,
        None,
    )
    # Without this the test passes vacuously: a fake that answers every
    # subprocess with exit 0 and empty stdout also answers "this
    # repository tracks no index", so the check would skip and the stage
    # would proceed without the generator ever running -- and would do the
    # same if the generator reported the index stale.
    assert any(len(c) > 2 and c[0] == sys.executable for c in ran), (
        "the index check skipped instead of judging"
    )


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
    rc, _reason = _run_crackerjack_stage(tree, "main", no_crackerjack=True)
    assert rc == EXIT_CRACKERJACK_FAILURE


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
        _stale_generator_in_an_applicable_repo,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_crackerjack_gate", _fake_gate
    )
    rc, _reason = _run_crackerjack_stage(tree, "main", no_crackerjack=False)
    assert rc == EXIT_CRACKERJACK_FAILURE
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
    reason = check_execution_index_current(TRUSTED_REPO_ROOT, "main")
    if reason is not None and "changes the generator" in reason:
        # A branch that edits the generator cannot be refereed by the
        # trusted one -- that refusal is the gate working, and there is
        # no agreement to measure until the change lands on the target.
        pytest.skip("this branch changes the generator; the gate defers it")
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
    elif result.returncode == EXECUTION_INDEX_CHECK_UNJUDGEABLE:
        assert reason is not None
        assert "cannot be judged" in reason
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
        monkeypatch.setattr("mahavishnu.core.merge_to_main.TRUSTED_REPO_ROOT", tmp_path)

        assert _trusted_repo_root(tmp_path) is None

    def test_the_main_checkout_is_preferred_over_the_import_derived_root(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A checkout holding ``main`` is the answer, whatever was imported."""
        main_checkout = tmp_path / "main"
        main_checkout.mkdir()
        monkeypatch.setattr("mahavishnu.core.merge_to_main.TRUSTED_REPO_ROOT", tmp_path)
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

        def _check(root: Path, base: str) -> str | None:
            seen["root"] = root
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

    def test_a_recheck_that_cannot_run_stops_the_landing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A second opinion that quietly withholds itself is not one.

        The re-check fails closed, like every other run of it: if it
        cannot run, the landing stops. A re-check that skipped would
        leave the stale-document window open on exactly the path it
        was added to close.
        """
        tree = tmp_path / "tree"
        tree.mkdir()

        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.subprocess.run",
            lambda *args, **kwargs: _Captured(returncode=0),
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.read_review_state", lambda _root: {}
        )
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.check_execution_index_current",
            lambda _root, _base: "execution index: the check cannot run",
        )

        returncode, stderr = run_squash_merge(tree, "main", "feature")

        assert returncode != 0
        assert "cannot run" in stderr


# --------------------------------------------------------------------------
# Applicability: a repository that tracks no index has nothing to judge
# --------------------------------------------------------------------------


def _make_real_repo(root: Path, *, track_index: bool) -> Path:
    """A real git repository, optionally with the index committed."""
    repo = root / ("tracked" if track_index else "untracked")
    repo.mkdir(parents=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
    (repo / "README.md").write_text("x\n", encoding="utf-8")
    if track_index:
        document = repo / EXECUTION_INDEX_DOCUMENT
        document.parent.mkdir(parents=True, exist_ok=True)
        document.write_text("# index\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.email=t@example.invalid",
            "-c",
            "user.name=t",
            "commit",
            "-q",
            "-m",
            "init",
        ],
        check=True,
    )
    return repo


def test_this_repository_tracks_the_index() -> None:
    """The suite's own applicability must never silently flip to "skip".

    Every other test in this file resolves its trusted root to the real
    checkout. If that checkout ever stopped tracking the index, the
    applicability gate would answer "nothing to judge" everywhere and this
    file would report green while checking nothing at all.
    """
    assert _repository_tracks_execution_index(TRUSTED_REPO_ROOT, "main") is True


def test_applicability_reads_the_committed_index(tmp_path: Path) -> None:
    """A repository tracks the index or it does not; no third answer."""
    assert _repository_tracks_execution_index(
        _make_real_repo(tmp_path, track_index=True), "main"
    )
    assert not _repository_tracks_execution_index(
        _make_real_repo(tmp_path, track_index=False), "main"
    )


def test_a_repository_without_a_tracked_index_has_nothing_to_judge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repo with no tracked index skips, and runs no generator at all.

    This is what unblocks akosha, crackerjack, session-buddy, oneiric and
    mcp-common: they carry plan corpora but no tracked index, so before
    this rule the check failed on a trusted generator that none of them is
    expected to have.
    """
    tree = _make_tree(tmp_path, exit_code=1)

    def _explode(cmd: list[str], *args: object, **kwargs: object) -> _Captured:
        if list(cmd)[:3] == ["git", "worktree", "list"]:
            return _Captured()
        if _is_applicability_probe(cmd):
            return _untracked_probe()
        raise AssertionError(f"the gate ran a subprocess: {cmd!r}")

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _explode)

    assert check_execution_index_current(tree, "main") is None


def test_a_candidate_cannot_skip_the_check_by_omitting_its_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A candidate with no index of its own does not get to skip the check.

    The candidate here has no tracked document at all. If applicability
    were read from the candidate's own ``HEAD`` alone, the check would
    skip and a branch could walk past it by deleting the document. It must
    still run and judge.

    This fakes the probes rather than using real repositories; the
    keying property itself is pinned against real repositories by
    test_a_repository_tracking_nothing_skips_even_when_the_trusted_root_
    tracks_it and its mirror.
    """
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    captured: dict[str, object] = {}

    def _fake_run(cmd: list[str], **kwargs: object) -> _Captured:
        captured["cmd"] = cmd
        if _is_applicability_probe(cmd):
            # The merge target tracks the index; the candidate's HEAD
            # does not. Answering "tracked" to both would leave the
            # candidate probe unreached, and the test would still pass
            # with applicability keyed to the candidate -- which is
            # exactly the defect it exists to catch.
            if "HEAD" in cmd:
                return _untracked_probe()
            return _tracked_probe()
        return _Captured()

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._generator_divergence",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _fake_run)

    assert check_execution_index_current(tree, "main") is None

    cmd = captured["cmd"]
    assert isinstance(cmd, list)
    assert cmd[2] == str(TRUSTED_REPO_ROOT / EXECUTION_INDEX_CHECK)


def test_an_unreadable_repository_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repository that cannot be read is a failure, never "nothing to judge".

    The probe exits non-zero for a missing directory, a path that is not a
    repository, a wedged git, an absent git, and a repository with no
    local ``refs/heads/main`` alike. All of them mean the same thing --
    the answer could not be established -- and the docstring calls that
    branch load-bearing, so it needs a test that fails if it ever starts
    skipping.
    """
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)

    def _fake_run(cmd: list[str], *args: object, **kwargs: object) -> _Captured:
        if list(cmd)[:3] == ["git", "worktree", "list"]:
            return _Captured()
        return _Captured(returncode=128)

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _fake_run)

    reason = check_execution_index_current(tree, "main")

    assert reason is not None
    assert "could not be established" in reason
    assert "cannot run" in reason


def test_a_candidate_introducing_the_first_index_does_not_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A branch adding the first index must be judged, not waved through.

    Applicability is "nothing to judge" only when *neither* side tracks the
    document. A repository whose ``main`` has no index but whose candidate
    introduces one is not that case: it reaches the trusted-generator
    requirement instead.
    """
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    ran: list[list[str]] = []

    def _fake_run(cmd: list[str], *args: object, **kwargs: object) -> _Captured:
        ran.append(list(cmd))
        return _Captured()

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._repository_tracks_execution_index",
        lambda _root, _base: False,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._candidate_tracks_execution_index",
        lambda _root: True,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._generator_divergence",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _fake_run)

    assert check_execution_index_current(tree, "main") is None
    assert any(len(c) > 2 and c[0] == sys.executable for c in ran), (
        "the check skipped a candidate that introduces the first index"
    )


def test_the_skip_is_announced_on_stderr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A skip must be distinguishable from a pass.

    Both return ``None``. Without a line on stderr an operator debugging a
    stale index cannot tell whether the gate ran at all.
    """
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)

    def _fake_run(cmd: list[str], *args: object, **kwargs: object) -> _Captured:
        if list(cmd)[:3] == ["git", "worktree", "list"]:
            return _Captured()
        if _is_applicability_probe(cmd):
            return _untracked_probe()
        raise AssertionError(f"unexpected subprocess: {cmd!r}")

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _fake_run)

    assert check_execution_index_current(tree, "main") is None
    assert "nothing to judge" in capsys.readouterr().err


def test_applicability_reads_main_not_the_checked_out_branch(tmp_path: Path) -> None:
    """The guard that would fail if the probe went back to reading HEAD.

    Every other real-repo test has HEAD and ``refs/heads/main`` agreeing,
    so a probe reading HEAD would pass the suite while a checkout sitting
    on another branch answered "no index" and the check skipped. This is
    that state: ``main`` carries the index, HEAD is on a branch that does
    not.
    """
    repo = _make_real_repo(tmp_path, track_index=True)
    subprocess.run(
        ["git", "-C", str(repo), "checkout", "-q", "-b", "other"], check=True
    )
    (repo / EXECUTION_INDEX_DOCUMENT).unlink()
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.email=t@example.invalid",
            "-c",
            "user.name=t",
            "commit",
            "-q",
            "-m",
            "drop the index on this branch only",
        ],
        check=True,
    )

    assert _repository_tracks_execution_index(repo, "main") is True
    # The candidate probe does read HEAD, and here HEAD genuinely lacks it.
    assert _candidate_tracks_execution_index(repo) is False


def test_a_wedged_or_absent_git_cannot_tell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A timeout and an absent git both fail closed, never skip.

    Both arms return ``None`` from the probe. Returning ``False`` there
    instead would skip silently, so neither arm may go untested.
    """
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)

    def _timeout(cmd: list[str], *args: object, **kwargs: object) -> _Captured:
        if list(cmd)[:3] == ["git", "worktree", "list"]:
            return _Captured()
        raise subprocess.TimeoutExpired(cmd, 300)

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _timeout)
    reason = check_execution_index_current(tree, "main")
    assert reason is not None
    assert "could not be established" in reason

    def _absent(cmd: list[str], *args: object, **kwargs: object) -> _Captured:
        if list(cmd)[:3] == ["git", "worktree", "list"]:
            return _Captured()
        raise OSError("git is not installed")

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _absent)
    reason = check_execution_index_current(tree, "main")
    assert reason is not None
    assert "could not be established" in reason


def test_an_unreadable_candidate_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second probe's cannot-tell arm, with the first answering "no index".

    The other fail-closed test answers 128 to both probes and stops at the
    first branch, so this one reaches the candidate arm specifically.
    """
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    probes = {"n": 0}

    def _fake_run(cmd: list[str], *args: object, **kwargs: object) -> _Captured:
        if list(cmd)[:3] == ["git", "worktree", "list"]:
            return _Captured()
        probes["n"] += 1
        if probes["n"] == 1:
            return _untracked_probe()
        return _Captured(returncode=128)

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _fake_run)

    reason = check_execution_index_current(tree, "main")

    assert reason is not None
    assert "candidate" in reason
    assert "could not be established" in reason


def test_a_repository_tracking_nothing_skips_even_when_the_trusted_root_tracks_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The assertion that catches a re-key to the trusted root.

    Re-keying applicability to the trusted root is the original cross-repo
    bug, and inside mahavishnu it is invisible because mahavishnu's main
    tracks the index. Here the trusted root tracks it and the candidate's
    repository does not: the check must skip, and a probe reading the
    trusted root would judge instead.
    """
    candidate = _make_real_repo(tmp_path / "candidate", track_index=False)
    trusted = _make_real_repo(tmp_path / "trusted", track_index=True)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._trusted_repo_root", lambda _root: trusted
    )

    assert check_execution_index_current(candidate, "main") is None


def test_a_repository_tracking_the_index_is_judged_even_when_the_trusted_root_does_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mirror of the test above, so neither keying passes by accident.

    A probe keyed on the trusted root would answer "nothing to judge"
    here and skip a repository that does track an index.

    The candidate's ``HEAD`` deliberately sits on a branch *without* the
    document. With ``HEAD`` carrying it, the candidate probe would rescue
    a trusted-root-keyed probe and this test would pass under the bug --
    which is exactly what it did when first written.
    """
    candidate = _make_real_repo(tmp_path / "candidate", track_index=True)
    subprocess.run(
        ["git", "-C", str(candidate), "checkout", "-q", "-b", "other"], check=True
    )
    (candidate / EXECUTION_INDEX_DOCUMENT).unlink()
    subprocess.run(["git", "-C", str(candidate), "add", "-A"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(candidate),
            "-c",
            "user.email=t@example.invalid",
            "-c",
            "user.name=t",
            "commit",
            "-q",
            "-m",
            "drop the index on this branch only",
        ],
        check=True,
    )
    trusted = _make_real_repo(tmp_path / "trusted", track_index=False)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._trusted_repo_root", lambda _root: trusted
    )

    reason = check_execution_index_current(candidate, "main")

    assert reason is not None


# --------------------------------------------------------------------------
# The merge target
# --------------------------------------------------------------------------


def test_the_target_ref_names_the_branch_the_merge_lands_on() -> None:
    """The merge target's ref, spelled out in full.

    The probe's anti-skip property rests on naming a branch of the
    repository the candidate cannot move. A bare name leaves that to
    git's own disambiguation rules, so the ref is spelled out -- and
    a remote-tracking base names the remote-tracking ref, not a local
    branch that may not exist.
    """
    assert _target_ref("main") == "refs/heads/main"
    assert _target_ref("release/2.0") == "refs/heads/release/2.0"
    assert _target_ref("origin/main") == "refs/remotes/origin/main"
    # A base already spelled as a full ref is taken as it is; prefixing
    # refs/heads/ onto it would name a ref that cannot exist.
    assert _target_ref("refs/heads/main") == "refs/heads/main"
    assert _target_ref("refs/remotes/origin/main") == "refs/remotes/origin/main"


def test_the_probe_refuses_a_base_the_landing_cannot_use() -> None:
    """A full ref that does not name a branch is not answered.

    Stage 4 checks the base out **by name**. ``git checkout`` on a
    full ref that is not a local branch -- a tag, or another remote's
    tracking ref -- leaves HEAD detached, and the squash would land on
    a floating ref that ``git gc`` reclaims: ``main`` would never
    move, stage 5 would push a ``main`` without the work, and the
    pipeline would report success.

    So the probe refuses a spelling the landing cannot use. Answering
    "cannot tell" is the loud failure; answering "this target tracks
    nothing" would be the skip that lets the merge through.
    """
    assert _target_ref("refs/tags/v1") is None
    assert _target_ref("refs/remotes/upstream/main") is None


def test_the_probe_and_the_landing_agree_on_every_spelling(tmp_path: Path) -> None:
    """The two consumers of the base name the same branch, or the probe refuses.

    The probe reads a ref; the landing checks out a name. When the two
    disagree about what a spelling means, the probe can answer for a
    base the landing will mishandle -- which is how a loud failure
    becomes a silent bad landing. Every spelling the pipeline accepts
    is therefore either understood by both or refused by the probe.
    """
    repo = _make_real_repo(tmp_path, track_index=True)
    spellings = (
        "main",
        "release/2.0",
        "origin/main",
        "refs/heads/main",
        "refs/remotes/origin/main",
        "refs/remotes/upstream/main",
        "refs/tags/v1",
    )
    for spelling in spellings:
        landing = _resolve_local_branch(spelling, repo)
        # Production hands the probe the *resolved* base, so that is
        # what the probe has to answer for.
        probe = _target_ref(landing)
        if probe is None:
            # Refused: the landing is never handed a spelling the
            # probe declined to answer for.
            assert landing.startswith("refs/"), (
                f"{spelling!r} resolves to {landing!r}, which the probe "
                "refused but which is not a full ref"
            )
            assert not landing.startswith("refs/heads/")
            assert not landing.startswith("refs/remotes/origin/")
            continue
        # Answered: the ref the probe reads must be the branch the
        # landing checks out.
        assert probe in {
            f"refs/heads/{landing}",
            f"refs/remotes/{landing}",
        }, (
            f"{spelling!r}: the probe reads {probe!r} but the landing "
            f"checks out {landing!r}"
        )


def test_a_base_that_is_not_a_branch_stops_the_merge_rather_than_skipping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A base the probe refuses is a failure, not "nothing to judge".

    The probe's refusal and the check's skip are different answers, and
    only one of them stops the merge. Answering "nothing to judge"
    here would let a merge onto a tag or onto another remote's tracking
    ref through -- and the landing would then check out a full ref,
    detach HEAD, and put the squash on a floating ref that the branch
    never receives.
    """
    candidate = _make_real_repo(tmp_path / "candidate", track_index=False)
    trusted = _make_real_repo(tmp_path / "trusted", track_index=False)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._trusted_repo_root", lambda _root: trusted
    )

    reason = check_execution_index_current(candidate, "refs/tags/v1")

    assert reason is not None, "a base that is not a branch must not skip"
    assert "does not name a branch" in reason


def _repo_with_a_second_tracked_branch(tmp_path: Path) -> Path:
    """A repository whose ``main`` tracks no index, but ``release/2.0`` does.

    The merge base is operator-overridable, so the trunk a merge lands
    on need not be ``main``. This is the state that a probe hardcoded
    to ``refs/heads/main`` cannot see: one branch tracks the index and
    the other does not.
    """
    repo = _make_real_repo(tmp_path, track_index=False)
    subprocess.run(
        ["git", "-C", str(repo), "checkout", "-q", "-b", "release/2.0"], check=True
    )
    document = repo / EXECUTION_INDEX_DOCUMENT
    document.parent.mkdir(parents=True, exist_ok=True)
    document.write_text("# index\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.email=t@example.invalid",
            "-c",
            "user.name=t",
            "commit",
            "-q",
            "-m",
            "track the index on this branch only",
        ],
        check=True,
    )
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "main"], check=True)
    return repo


def test_the_applicability_probe_reads_the_merge_target(tmp_path: Path) -> None:
    """A trunk named something else is judged against that trunk.

    Hardcoding ``refs/heads/main`` made a merge into any other trunk
    answer about a branch the merge never touches. A trunk that tracks
    the index then reads as tracking nothing, and the check skips on a
    repository that has a document to judge.
    """
    repo = _repo_with_a_second_tracked_branch(tmp_path)

    assert _repository_tracks_execution_index(repo, "release/2.0") is True
    assert _repository_tracks_execution_index(repo, "main") is False


def test_a_merge_into_a_non_main_target_is_judged_not_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check runs against the trunk the merge lands on.

    The skip is for a repository that tracks no index. A repository
    whose *target* tracks one must be judged even when the branch
    named ``main`` tracks none -- otherwise a merge into that trunk
    publishes a stale index with the output of a skip.
    """
    repo = _repo_with_a_second_tracked_branch(tmp_path)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._generator_divergence",
        lambda *args, **kwargs: [],
    )

    def _fake_run(cmd: list[str], *args: object, **kwargs: object) -> _Captured:
        """Answer the probe by the ref it names, and the generator as stale.

        The target branch tracks the index and the candidate's HEAD
        does not, so the ref is what decides whether the check judges
        or skips.
        """
        if _is_applicability_probe(cmd):
            if "refs/heads/release/2.0" in cmd:
                return _tracked_probe()
            return _untracked_probe()
        return _Captured(returncode=1)

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _fake_run)

    reason = check_execution_index_current(repo, "release/2.0")

    assert reason is not None
    assert "python scripts/regenerate_execution_index.py" in reason
    # The same tree judged against a target that tracks nothing has
    # nothing to judge, and says so rather than failing.
    assert check_execution_index_current(repo, "main") is None


def test_a_target_carried_only_as_a_remote_ref_is_readable(tmp_path: Path) -> None:
    """A repository that carries the target only as ``origin/<name>``.

    ``refs/heads/<name>`` does not exist there, so a probe naming it
    cannot tell "this target tracks nothing" from "I cannot read this
    target" -- and the merge is blocked with "could not be
    established" on a repository that simply carries the branch
    remotely. The remote-tracking ref names the same branch and is
    readable.
    """
    repo = _make_real_repo(tmp_path, track_index=True)
    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "main"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    subprocess.run(
        ["git", "-C", str(repo), "checkout", "-q", "-b", "spare"], check=True
    )
    subprocess.run(["git", "-C", str(repo), "branch", "-D", "main"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "update-ref", "refs/remotes/origin/main", sha],
        check=True,
    )

    assert _repository_tracks_execution_index(repo, "origin/main") is True
    # The local branch is gone, so a probe naming it cannot tell --
    # which is a failure, not a skip.
    assert _repository_tracks_execution_index(repo, "main") is None


def test_the_probe_uses_a_tighter_ceiling_than_the_generator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A metadata probe is not a corpus render.

    The check makes up to three subprocess calls. Giving the probes
    the generator's ceiling turned a 300-second wedge into a
    900-second one -- twice over, because the check runs once before
    the rebase and once after it. The probe reads one path; it needs a
    ceiling, but not the generator's.
    """
    seen: list[int | None] = []

    def _fake_run(cmd: list[str], *args: object, **kwargs: object) -> _Captured:
        seen.append(kwargs.get("timeout"))
        return _Captured(returncode=0)

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", _fake_run)

    _tracks_execution_index(tmp_path, "refs/heads/main")

    assert seen == [EXECUTION_INDEX_PROBE_TIMEOUT]
    assert EXECUTION_INDEX_PROBE_TIMEOUT < EXECUTION_INDEX_CHECK_TIMEOUT


def test_the_probe_reads_the_document_from_the_repository_root(
    tmp_path: Path,
) -> None:
    """The pathspec is relative to the top of the repository.

    A plain pathspec is relative to the current directory inside the
    repository, so a root that is a subdirectory would look for the
    document *inside that subdirectory*, find nothing, and exit 0 --
    a silent "tracks nothing" where the answer was "tracks it". The
    ``:(top)`` prefix makes the pathspec root-relative, so the answer
    does not depend on where the probe was pointed.
    """
    repo = _make_real_repo(tmp_path, track_index=True)
    subdirectory = repo / "docs"
    assert subdirectory.is_dir()

    assert _tracks_execution_index(repo, "refs/heads/main") is True
    assert _tracks_execution_index(subdirectory, "refs/heads/main") is True


def test_the_stage_judges_the_base_it_was_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The base the stage is handed is the base the check judges.

    The review that found the hardcoded ``refs/heads/main`` was a
    threading defect: the check was handed no base at all. A guard that
    the base reaches the check pins that, so re-keying the check to a
    fixed ref again would fail here.
    """
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    seen: dict[str, str] = {}

    def _check(root: Path, base: str) -> str | None:
        seen["base"] = base
        return None

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.check_execution_index_current",
        _check,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.subprocess.run",
        lambda *args, **kwargs: _Captured(returncode=0),
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.read_review_state", lambda _root: {}
    )

    run_squash_merge(tree, "release/2.0", "feature")

    assert seen["base"] == "release/2.0"


def test_the_gate_stage_judges_the_base_it_was_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same threading, through the gate stage."""
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    seen: dict[str, str] = {}

    def _check(root: Path, base: str) -> str | None:
        seen["base"] = base
        return None

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.check_execution_index_current",
        _check,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_crackerjack_gate",
        lambda *args, **kwargs: (0, ""),
    )

    _run_crackerjack_stage(tree, "release/2.0", no_crackerjack=False)

    assert seen["base"] == "release/2.0"


def test_a_repository_with_nothing_to_judge_needs_no_trusted_generator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing to judge means no referee is needed.

    The trusted-root failure used to be raised before the applicability
    probe, so a repository that tracks no index at all failed closed on
    a generator it would never have run -- the very repositories this
    work exists to unblock. Asking whether there is anything to judge
    first makes the skip reachable.
    """
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._trusted_repo_root", lambda _root: None
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._repository_tracks_execution_index",
        lambda _root, _base: False,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._candidate_tracks_execution_index",
        lambda _root: False,
    )

    assert check_execution_index_current(tree, "main") is None


def test_a_repository_with_an_index_still_needs_a_trusted_generator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The self-referee guard survives the reorder.

    A repository that tracks an index needs someone else to judge it.
    With no trusted root the candidate would be refereeing its own
    index -- and that still fails closed.
    """
    tree = tmp_path / "tree"
    (tree / ".git").mkdir(parents=True)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._trusted_repo_root", lambda _root: None
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._repository_tracks_execution_index",
        lambda _root, _base: True,
    )

    reason = check_execution_index_current(tree, "main")

    assert reason is not None
    assert "no trusted generator" in reason
