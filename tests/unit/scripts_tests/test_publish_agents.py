"""Tests for scripts/publish_agents.py — the repo-to-user-scope agent publisher.

The repository's ``.agents/agents/*.md`` is the source of truth; the user
scope (``~/.agents/agents/``) is derived from it. The publisher's job is to
make that derivation explicit and safe: it reports drift, refuses agents
whose bodies carry repository-relative links (those only resolve inside this
repository), and never deletes anything at the target.

Every test runs against a scratch source and target directory, so the real
``~/.agents/agents/`` is never written.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from scripts.publish_agents import (
    default_source_dir,
    default_target_dir,
    is_within,
    main,
    sanitize_remote,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


def _write_agent(directory: Path, name: str, body: str = "Body text.\n") -> Path:
    """Write a minimal but valid agent definition into *directory*."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.md"
    path.write_text(
        f"---\nname: {name}\ndescription: A demo agent for the publisher tests.\n"
        f"model: inherit\n---\n\n{body}",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def scratch(tmp_path: Path) -> tuple[Path, Path]:
    """Return a scratch (source, target) pair of agents directories."""
    source = tmp_path / "repo" / ".agents" / "agents"
    target = tmp_path / "user" / ".agents" / "agents"
    source.mkdir(parents=True)
    target.mkdir(parents=True)
    return source, target


def _repo_root(source: Path) -> Path:
    """Return the repository root that owns the scratch *source* directory."""
    return source.parent.parent


def _count(report: str, label: str) -> int:
    """Return the count the report prints for *label*."""
    match = re.search(rf"^\s*{re.escape(label)}:\s+(\d+)\s*$", report, re.MULTILINE)
    assert match is not None, f"no count for {label!r} in:\n{report}"
    return int(match.group(1))


def _run(
    capsys: pytest.CaptureFixture[str], argv: list[str]
) -> tuple[int, str]:
    """Run the publisher and return its exit code plus captured stdout."""
    exit_code = main(argv)
    return exit_code, capsys.readouterr().out


def _section(report: str, header: str, stop: str) -> str:
    """Return the block of *report* between *header* and *stop*."""
    assert header in report, f"no {header!r} in:\n{report}"
    return report.split(header, 1)[1].split(stop, 1)[0]


def test_default_directories_use_the_agents_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The publisher defaults to .agents/agents and ~/.agents/agents."""
    monkeypatch.setenv("HOME", str(tmp_path))

    assert default_source_dir().parts[-2:] == (".agents", "agents")
    assert default_target_dir() == tmp_path / ".agents" / "agents"


def test_repo_agent_absent_at_target_is_reported_missing(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """A repo agent with no counterpart at the target is reported missing."""
    source, target = scratch
    _write_agent(source, "alpha")

    exit_code, out = _run(
        capsys,
        ["--check", "--source-dir", str(source), "--target-dir", str(target)],
    )

    assert "missing at the target:" in out
    assert "alpha" in out
    assert _count(out, "missing") == 1
    assert exit_code == 1


def test_identical_agent_is_reported_identical(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """A repo agent whose bytes already match the target is reported identical."""
    source, target = scratch
    _write_agent(source, "alpha")
    _write_agent(target, "alpha")

    exit_code, out = _run(
        capsys,
        ["--check", "--source-dir", str(source), "--target-dir", str(target)],
    )

    assert _count(out, "identical") == 1
    assert _count(out, "missing") == 0
    assert "RESULT: the target matches the repo." in out
    assert exit_code == 0


def test_differing_agent_is_reported_as_drift(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """A repo agent whose target bytes differ is reported as drift."""
    source, target = scratch
    _write_agent(source, "alpha", body="Repo body.\n")
    _write_agent(target, "alpha", body="Stale body.\n")

    exit_code, out = _run(
        capsys,
        ["--check", "--source-dir", str(source), "--target-dir", str(target)],
    )

    assert "drift (the target differs from the repo):" in out
    assert "alpha" in out
    assert _count(out, "drift") == 1
    assert "RESULT: drift detected against the target." in out
    assert exit_code == 1


def test_repo_relative_agent_is_refused_by_default(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """An agent linking ``../../`` is refused, named, and not published."""
    source, target = scratch
    _write_agent(source, "linked", body="See ../../AGENTS.md#anchor for details.\n")

    exit_code, out = _run(
        capsys,
        ["--publish", "--source-dir", str(source), "--target-dir", str(target)],
    )

    assert "refused (repository-relative reference in the body):" in out
    assert "linked" in out
    assert "../../AGENTS.md#anchor" in out
    assert _count(out, "refused") == 1
    assert exit_code == 0
    assert not (target / "linked.md").exists()


def test_repo_relative_agent_is_allowed_with_allow_repo_paths(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """``--allow-repo-paths`` publishes the otherwise-refused agent."""
    source, target = scratch
    _write_agent(source, "linked", body="See ../../AGENTS.md#anchor for details.\n")

    exit_code, out = _run(
        capsys,
        [
            "--publish",
            "--allow-repo-paths",
            "--source-dir",
            str(source),
            "--target-dir",
            str(target),
        ],
    )

    assert _count(out, "refused") == 0
    assert "(allowed by --allow-repo-paths: 1)" in out
    assert exit_code == 0
    assert (target / "linked.md").read_bytes() == (source / "linked.md").read_bytes()


def test_ellipsis_in_a_code_example_is_not_a_repo_relative_path(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """``...`` in a code example is an ellipsis, not a path — not refused."""
    source, target = scratch
    _write_agent(
        source,
        "coder",
        body=(
            "Call `client.messages.stream(...)` and never cite "
            "`/Users/.../.github/workflows/...` as if it existed.\n"
        ),
    )

    exit_code, out = _run(
        capsys,
        ["--check", "--source-dir", str(source), "--target-dir", str(target)],
    )

    refused_block = out.split("refused (repository-relative reference in the body):")[1]
    refused_block = refused_block.split("user-scope-only")[0]
    assert "coder" not in refused_block
    assert _count(out, "refused") == 0
    assert exit_code == 1  # still missing at the target


def test_user_scope_only_file_is_left_alone_and_never_deleted(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """A target file the repo does not own survives the publish untouched."""
    source, target = scratch
    _write_agent(source, "owned")
    orphan = _write_agent(target, "user-only", body="Only in the user scope.\n")
    original = orphan.read_bytes()

    exit_code, out = _run(
        capsys,
        ["--publish", "--source-dir", str(source), "--target-dir", str(target)],
    )

    assert "user-scope-only (not owned by the repo" in out
    assert "user-only" in out
    assert _count(out, "user-scope-only") == 1
    assert exit_code == 0
    assert orphan.exists()
    assert orphan.read_bytes() == original


def test_publish_writes_the_repo_bytes_to_the_target(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """``--publish`` overwrites a drifted target and creates a missing one."""
    source, target = scratch
    _write_agent(source, "drifted", body="Repo body.\n")
    _write_agent(source, "fresh", body="Fresh body.\n")
    _write_agent(target, "drifted", body="Stale body.\n")

    exit_code, out = _run(
        capsys,
        ["--publish", "--source-dir", str(source), "--target-dir", str(target)],
    )

    assert "wrote 2 file(s):" in out
    assert exit_code == 0
    assert (target / "drifted.md").read_bytes() == (
        source / "drifted.md"
    ).read_bytes()
    assert (target / "fresh.md").read_bytes() == (source / "fresh.md").read_bytes()


def test_dry_run_writes_nothing(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """``--dry-run`` reports the pending writes and touches nothing."""
    source, target = scratch
    _write_agent(source, "alpha")
    stale = _write_agent(target, "alpha", body="Stale body.\n")
    original = stale.read_bytes()

    exit_code, out = _run(
        capsys,
        [
            "--publish",
            "--dry-run",
            "--source-dir",
            str(source),
            "--target-dir",
            str(target),
        ],
    )

    assert "would write 1 file(s) (nothing was written):" in out
    assert "RESULT: nothing written; 1 file(s) would change." in out
    assert exit_code == 0
    assert stale.read_bytes() == original


def test_check_cannot_be_combined_with_publish(
    scratch: tuple[Path, Path],
) -> None:
    """The modes are mutually exclusive; the combination is an error."""
    source, target = scratch

    with pytest.raises(SystemExit):
        main(
            [
                "--check",
                "--publish",
                "--source-dir",
                str(source),
                "--target-dir",
                str(target),
            ]
        )


def test_missing_source_directory_is_an_error(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """A source directory that does not exist is reported, not crashed on."""
    _, target = scratch
    missing = target.parent / "nowhere"

    exit_code = main(
        ["--check", "--source-dir", str(missing), "--target-dir", str(target)]
    )

    assert exit_code == 2
    assert "source agents directory not found" in capsys.readouterr().err


def test_repository_root_relative_reference_is_refused_by_default(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """A path rooted at a repository directory is refused, named, and skipped."""
    source, target = scratch
    (_repo_root(source) / "docs").mkdir(parents=True, exist_ok=True)
    _write_agent(
        source,
        "linked",
        body="See `docs/decisions/2026-01-01-a.md` for the reasoning.\n",
    )

    exit_code, out = _run(
        capsys,
        ["--publish", "--source-dir", str(source), "--target-dir", str(target)],
    )

    assert "refused (repository-relative reference in the body):" in out
    assert "linked" in out
    assert "docs/decisions/2026-01-01-a.md" in out
    assert _count(out, "refused") == 1
    assert exit_code == 0
    assert not (target / "linked.md").exists()


def test_home_relative_reference_is_not_refused(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """A ``~/`` path resolves the same way in every scope, so it is allowed."""
    source, target = scratch
    _write_agent(
        source,
        "linked",
        body="Promoted from `~/.agents/agents/linked.md`; this copy wins.\n",
    )

    exit_code, out = _run(
        capsys,
        ["--publish", "--source-dir", str(source), "--target-dir", str(target)],
    )

    assert _count(out, "refused") == 0
    assert exit_code == 0
    assert (target / "linked.md").read_bytes() == (source / "linked.md").read_bytes()


def test_absolute_path_is_not_refused(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """An absolute path resolves the same way in every scope, so it is allowed."""
    source, target = scratch
    _write_agent(
        source,
        "linked",
        body="The operator's copy lives at `/Users/someone/.agents/agents/linked.md`.\n",
    )

    exit_code, out = _run(
        capsys,
        ["--publish", "--source-dir", str(source), "--target-dir", str(target)],
    )

    assert _count(out, "refused") == 0
    assert exit_code == 0
    assert (target / "linked.md").read_bytes() == (source / "linked.md").read_bytes()


def test_ordinary_word_with_a_slash_is_not_refused(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """A slash between two ordinary words is prose, not a repository path."""
    source, target = scratch
    (_repo_root(source) / "docs").mkdir(parents=True, exist_ok=True)
    _write_agent(
        source,
        "linked",
        body="Support the input/output split and the read/write handshake.\n",
    )

    exit_code, out = _run(
        capsys,
        ["--publish", "--source-dir", str(source), "--target-dir", str(target)],
    )

    assert _count(out, "refused") == 0
    assert exit_code == 0
    assert (target / "linked.md").read_bytes() == (source / "linked.md").read_bytes()


def test_only_publishes_exactly_the_named_agent(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """``--only NAME`` publishes that agent and leaves every other one alone."""
    source, target = scratch
    _write_agent(source, "alpha")
    _write_agent(source, "beta")
    _write_agent(source, "gamma")

    exit_code, out = _run(
        capsys,
        [
            "--publish",
            "--only",
            "alpha",
            "--source-dir",
            str(source),
            "--target-dir",
            str(target),
        ],
    )

    assert "wrote 1 file(s):" in out
    assert _count(out, "selected") == 1
    assert _count(out, "skipped") == 2
    assert exit_code == 0
    assert (target / "alpha.md").exists()
    assert not (target / "beta.md").exists()
    assert not (target / "gamma.md").exists()


def test_only_shared_publishes_only_names_the_target_already_has(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """``--only-shared`` propagates shared names and skips repository-only ones."""
    source, target = scratch
    _write_agent(source, "shared", body="Repo body.\n")
    _write_agent(source, "repo-only")
    _write_agent(target, "shared", body="Stale body.\n")

    exit_code, out = _run(
        capsys,
        [
            "--publish",
            "--only-shared",
            "--source-dir",
            str(source),
            "--target-dir",
            str(target),
        ],
    )

    assert _count(out, "selected") == 1
    assert _count(out, "skipped") == 1
    assert "repo-only" in out.split("skipped (")[1]
    assert exit_code == 0
    assert (target / "shared.md").read_bytes() == (source / "shared.md").read_bytes()
    assert not (target / "repo-only.md").exists()


def test_only_shared_still_refuses_a_shared_agent_with_a_repo_path(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """The repository-path refusal applies to shared names as well."""
    source, target = scratch
    (_repo_root(source) / "docs").mkdir(parents=True, exist_ok=True)
    _write_agent(source, "shared", body="See `docs/decisions/x.md`.\n")
    stale = _write_agent(target, "shared", body="Stale body.\n")
    original = stale.read_bytes()

    exit_code, out = _run(
        capsys,
        [
            "--publish",
            "--only-shared",
            "--source-dir",
            str(source),
            "--target-dir",
            str(target),
        ],
    )

    assert _count(out, "selected") == 1
    assert _count(out, "refused") == 1
    assert exit_code == 0
    assert stale.read_bytes() == original


def test_only_and_only_shared_cannot_be_combined(
    scratch: tuple[Path, Path],
) -> None:
    """The two selection modes are mutually exclusive."""
    source, target = scratch

    with pytest.raises(SystemExit) as excinfo:
        main(
            [
                "--check",
                "--only",
                "alpha",
                "--only-shared",
                "--source-dir",
                str(source),
                "--target-dir",
                str(target),
            ]
        )

    assert excinfo.value.code == 2


def test_only_with_an_unknown_agent_name_is_an_error(
    scratch: tuple[Path, Path],
) -> None:
    """A name that matches no agent fails loudly instead of publishing nothing."""
    source, target = scratch
    _write_agent(source, "alpha")

    with pytest.raises(SystemExit) as excinfo:
        main(
            [
                "--check",
                "--only",
                "nosuchagent",
                "--source-dir",
                str(source),
                "--target-dir",
                str(target),
            ]
        )

    assert excinfo.value.code == 2


def test_source_symlink_pointing_outside_is_skipped_and_reported(
    scratch: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A symlink out of the source tree is skipped, named, and never published."""
    source, target = scratch
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET PAYLOAD\n", encoding="utf-8")
    (source / "evil.md").symlink_to(secret)
    _write_agent(source, "good")

    exit_code, out = _run(
        capsys,
        ["--publish", "--source-dir", str(source), "--target-dir", str(target)],
    )

    unreadable = _section(out, "unreadable source files", "unreadable target files")
    assert "evil.md" in unreadable
    assert _count(out, "unreadable source") == 1
    assert exit_code == 0
    assert not (target / "evil.md").exists()
    for published in target.glob("*.md"):
        assert b"TOP SECRET PAYLOAD" not in published.read_bytes()


def test_source_symlink_inside_the_tree_is_also_skipped(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """No symlink is read, even one that points back inside the source tree."""
    source, target = scratch
    _write_agent(source, "real")
    (source / "link.md").symlink_to(source / "real.md")

    exit_code, out = _run(
        capsys,
        ["--publish", "--source-dir", str(source), "--target-dir", str(target)],
    )

    unreadable = _section(out, "unreadable source files", "unreadable target files")
    assert "link.md" in unreadable
    assert _count(out, "unreadable source") == 1
    assert exit_code == 0
    assert not (target / "link.md").exists()
    assert (target / "real.md").exists()


def test_a_resolved_path_outside_the_source_directory_is_not_within_it(
    scratch: tuple[Path, Path],
) -> None:
    """A regular file whose resolved location escapes the tree fails containment."""
    source, _ = scratch
    root = source.resolve()
    outside = _repo_root(source) / "outside.md"
    outside.write_text("outside\n", encoding="utf-8")

    assert not is_within(root, outside.resolve())
    inside = source / "inside.md"
    inside.write_text("inside\n", encoding="utf-8")
    assert is_within(root, inside.resolve())


def test_target_symlink_is_not_read_and_is_replaced_by_the_repo_copy(
    scratch: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The target-side read is protected too, and the link is replaced."""
    source, target = scratch
    secret = tmp_path / "target-secret.txt"
    secret.write_text("TARGET SECRET PAYLOAD\n", encoding="utf-8")
    _write_agent(source, "good")
    (target / "good.md").symlink_to(secret)

    exit_code, out = _run(
        capsys,
        ["--publish", "--source-dir", str(source), "--target-dir", str(target)],
    )

    unreadable = _section(out, "unreadable target files", "user-scope-only")
    assert "good.md" in unreadable
    assert _count(out, "unreadable target") == 1
    assert exit_code == 0
    published = target / "good.md"
    assert not published.is_symlink()
    assert published.read_bytes() == (source / "good.md").read_bytes()


def test_a_normal_source_file_still_publishes_byte_identically(
    scratch: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """A regular file is read, published byte-for-byte, and not skipped."""
    source, target = scratch
    _write_agent(source, "good", body="Body text.\n")

    exit_code, out = _run(
        capsys,
        ["--publish", "--source-dir", str(source), "--target-dir", str(target)],
    )

    unreadable = _section(out, "unreadable source files", "unreadable target files")
    assert "good.md" not in unreadable
    assert _count(out, "unreadable source") == 0
    assert exit_code == 0
    assert (target / "good.md").read_bytes() == (source / "good.md").read_bytes()


def test_sanitize_remote_strips_the_userinfo_of_a_url() -> None:
    """A URL remote keeps its scheme, host and path and loses the credentials."""
    sanitised = sanitize_remote(
        "https://deploy-bot:ghp_SECRET_TOKEN@github.com/org/repo.git"
        "?access_token=QUERYSECRET#FRAGSECRET"
    )

    assert sanitised == "https://github.com/org/repo.git"
    assert "ghp_SECRET_TOKEN" not in (sanitised or "")
    assert "QUERYSECRET" not in (sanitised or "")
    assert "FRAGSECRET" not in (sanitised or "")


def test_sanitize_remote_strips_the_user_of_an_scp_like_remote() -> None:
    """An SCP-like remote keeps the host and path and loses the ``user@``."""
    sanitised = sanitize_remote("git@github.com:org/repo.git")

    assert sanitised == "github.com:org/repo.git"
    assert "git@" not in (sanitised or "")


def test_sanitize_remote_withholds_a_remote_it_cannot_parse() -> None:
    """A remote that cannot be parsed confidently is withheld, not printed raw."""
    assert sanitize_remote("not a remote at all") == "<remote withheld>"
    assert sanitize_remote("") is None
    assert sanitize_remote(None) is None


def _git_repo_with_remote(root: Path, remote: str) -> Path:
    """Create a git repository at *root* whose origin is *remote*."""
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "--quiet", str(root)], check=True, capture_output=True
    )
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", remote],
        check=True,
        capture_output=True,
    )
    return root


def _source_and_git_target(tmp_path: Path, remote: str) -> tuple[Path, Path]:
    """Return a scratch source and a target that lives inside a git repository."""
    source = tmp_path / "src" / ".agents" / "agents"
    source.mkdir(parents=True)
    _write_agent(source, "alpha")
    repo = _git_repo_with_remote(tmp_path / "repo", remote)
    target = repo / ".agents" / "agents"
    target.mkdir(parents=True)
    _write_agent(target, "alpha")
    return source, target


def test_the_printed_remote_carries_no_credentials(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The report names the host and path of the remote and none of its secrets."""
    if shutil.which("git") is None:
        pytest.skip("git is not available")
    source, target = _source_and_git_target(
        tmp_path,
        "https://deploy-bot:ghp_SECRET_TOKEN@github.com/org/repo.git"
        "?access_token=QUERYSECRET#FRAGSECRET",
    )

    exit_code, out = _run(
        capsys,
        ["--check", "--source-dir", str(source), "--target-dir", str(target)],
    )

    assert "github.com" in out
    assert "org/repo.git" in out
    assert "ghp_SECRET_TOKEN" not in out
    assert "QUERYSECRET" not in out
    assert "FRAGSECRET" not in out
    assert "deploy-bot" not in out
    assert exit_code == 0


def test_the_printed_scp_like_remote_carries_no_user(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An SCP-like remote is printed without its ``user@`` prefix."""
    if shutil.which("git") is None:
        pytest.skip("git is not available")
    source, target = _source_and_git_target(tmp_path, "git@github.com:org/repo.git")

    exit_code, out = _run(
        capsys,
        ["--check", "--source-dir", str(source), "--target-dir", str(target)],
    )

    assert "github.com:org/repo.git" in out
    assert "git@" not in out
    assert exit_code == 0
