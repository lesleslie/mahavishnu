"""Tests for the Pax turn-end auto-commit and Session-Buddy checkpoint hooks.

``.pax/home-assets/pax/hooks/scripts/auto-commit-turn.py`` baselines dirty paths
at prompt submit and commits only the paths that changed during a turn, so a
session working directly on ``main`` cannot lose edits to another session's
checkout/reset/rebase. Its sibling ``sb-session-checkpoint.py`` calls
Session-Buddy's checkpoint at ``session_end`` with the changed paths as
``explicit_files``.
"""

from __future__ import annotations

import base64
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPTS = _REPO_ROOT / ".pax" / "home-assets" / "pax" / "hooks" / "scripts"
_AUTO_COMMIT = _SCRIPTS / "auto-commit-turn.py"
_SB_CHECKPOINT = _SCRIPTS / "sb-session-checkpoint.py"
_HOOKS_JSON = _REPO_ROOT / ".pax" / "home-assets" / "pax" / "hooks" / "hooks.json"

pytestmark = pytest.mark.unit


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def hook(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """The auto-commit hook module with its state dir pointed at tmp_path."""
    state = tmp_path / "auto-commit-state"
    monkeypatch.setenv("PAX_AUTO_COMMIT_STATE_DIR", str(state))
    module = _load("pax_auto_commit_turn_test", _AUTO_COMMIT)
    assert state == module.STATE_DIR
    return module


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    if shutil.which("git") is None:
        pytest.skip("git not on PATH")
    repo = tmp_path / "demo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def _head(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def test_hooks_manifest_registers_both_hooks() -> None:
    data = json.loads(_HOOKS_JSON.read_text(encoding="utf-8"))
    by_script = {}
    for entry in data["hooks"]:
        command = " ".join(str(part) for part in entry["command"])
        for name in ("auto-commit-turn.py", "sb-session-checkpoint.py"):
            if name in command:
                by_script.setdefault(name, []).append(
                    (entry["event"], entry["timeout"])
                )
    assert sorted(by_script["auto-commit-turn.py"]) == [
        ("pre_compact", 20),
        ("session_end", 20),
        ("session_start", 10),
        ("turn_end", 20),
        ("user_prompt_submit", 10),
    ]
    assert by_script["sb-session-checkpoint.py"] == [("session_end", 10)]


def test_turn_commits_only_paths_changed_since_baseline(hook, git_repo: Path) -> None:
    # Another session's pre-existing dirty edit is in the baseline and untouched.
    (git_repo / "OTHER.txt").write_text("someone else's work\n", encoding="utf-8")
    hook.record(str(git_repo), "session-1")
    (git_repo / "README.md").write_text("changed by us\n", encoding="utf-8")
    (git_repo / "new.txt").write_text("new file\n", encoding="utf-8")

    sha = hook.commit(str(git_repo), "session-1")

    assert sha is not None
    assert _head(git_repo).startswith(_git(git_repo, "rev-parse", sha).stdout.strip())
    message = _git(git_repo, "log", "-1", "--format=%s").stdout
    assert message.startswith("checkpoint: demo turn auto-commit")
    changed = _git(git_repo, "show", "--name-only", "--format=", "HEAD").stdout.split()
    assert set(changed) == {"README.md", "new.txt"}
    # The other session's dirty file is still uncommitted.
    status = _git(git_repo, "status", "--porcelain").stdout
    assert "?? OTHER.txt" in status


def test_clean_turn_makes_no_commit(hook, git_repo: Path) -> None:
    hook.record(str(git_repo), "session-1")
    before = _head(git_repo)

    assert hook.commit(str(git_repo), "session-1") is None

    assert _head(git_repo) == before


def test_turn_that_committed_its_work_makes_no_extra_commit(
    hook, git_repo: Path
) -> None:
    hook.record(str(git_repo), "session-1")
    (git_repo / "README.md").write_text("committed\n", encoding="utf-8")
    _git(git_repo, "commit", "-q", "-am", "real commit")
    before = _head(git_repo)

    assert hook.commit(str(git_repo), "session-1") is None

    assert _head(git_repo) == before


def test_deleted_file_is_committed(hook, git_repo: Path) -> None:
    hook.record(str(git_repo), "session-1")
    (git_repo / "README.md").unlink()

    assert hook.commit(str(git_repo), "session-1") is not None
    assert "README.md" not in _git(git_repo, "ls-files").stdout


def test_merge_in_progress_is_skipped(hook, git_repo: Path) -> None:
    hook.record(str(git_repo), "session-1")
    (git_repo / "README.md").write_text("in progress\n", encoding="utf-8")
    (git_repo / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n", encoding="utf-8")
    before = _head(git_repo)

    assert hook.commit(str(git_repo), "session-1") is None
    assert _head(git_repo) == before


def test_no_baseline_records_one_without_committing(hook, git_repo: Path) -> None:
    (git_repo / "README.md").write_text("dirty\n", encoding="utf-8")
    before = _head(git_repo)

    assert hook.commit(str(git_repo), "session-1") is None

    assert _head(git_repo) == before
    assert (hook.STATE_DIR / "session-1.json").is_file()


def test_record_commits_previous_turn_leftovers(hook, git_repo: Path) -> None:
    hook.record(str(git_repo), "session-1")
    (git_repo / "README.md").write_text("leftover\n", encoding="utf-8")
    before = _head(git_repo)

    hook.record(str(git_repo), "session-1")

    assert _head(git_repo) != before
    assert _git(git_repo, "status", "--porcelain").stdout.strip() == ""


def test_main_dispatches_on_payload_event(
    hook, git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(event: str) -> int:
        monkeypatch.setattr(
            sys,
            "stdin",
            io.StringIO(
                json.dumps(
                    {
                        "session_id": "session-main",
                        "cwd": str(git_repo),
                        "hook_event_name": event,
                    }
                )
            ),
        )
        return hook.main([])

    assert run("UserPromptSubmit") == 0
    (git_repo / "README.md").write_text("from turn\n", encoding="utf-8")
    assert run("Stop") == 0
    assert _git(git_repo, "log", "-1", "--format=%s").stdout.startswith(
        "checkpoint: demo turn auto-commit"
    )
    # A final session_end pass removes the session's baseline state.
    assert run("SessionEnd") == 0
    assert not (hook.STATE_DIR / "session-main.json").exists()


def test_hook_outside_git_exits_zero(
    hook, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hook.record(str(tmp_path), "session-1")
    assert hook.commit(str(tmp_path), "session-1") is None
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(json.dumps({"session_id": "s", "cwd": str(tmp_path)})),
    )
    assert hook.main(["record"]) == 0
    assert not (hook.STATE_DIR / "s.json").exists()


def test_sb_checkpoint_passes_explicit_changed_files(
    hook, git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sb = _load("pax_sb_checkpoint_test", _SB_CHECKPOINT)
    hook.record(str(git_repo), "session-1")
    (git_repo / "README.md").write_text("changed\n", encoding="utf-8")
    (git_repo / "left.txt").write_text("also\n", encoding="utf-8")

    files = sb.explicit_files(str(git_repo), "session-1")

    assert files == ["README.md", "left.txt"]

    captured: dict[str, object] = {}
    monkeypatch.setattr(sb, "_server_is_up", lambda: True)
    monkeypatch.setattr(
        sb, "call_tool", lambda name, args, **_: captured.update(name=name, args=args)
    )
    sb._worker({"cwd": str(git_repo), "session_id": "session-1"})
    assert captured["name"] == "session_buddy_checkpoint"
    assert captured["args"] == {
        "working_directory": str(git_repo),
        "explicit_files": ["README.md", "left.txt"],
    }


def test_sb_checkpoint_worker_skips_when_server_is_down(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PAX_AUTO_COMMIT_STATE_DIR", str(tmp_path / "state"))
    sb = _load("pax_sb_checkpoint_down_test", _SB_CHECKPOINT)
    monkeypatch.setattr(sb, "_server_is_up", lambda: False)
    called: list[str] = []
    monkeypatch.setattr(sb, "call_tool", lambda *a, **k: called.append("called"))

    sb._worker({"cwd": str(tmp_path), "session_id": "s"})

    assert called == []


def test_sb_checkpoint_main_does_not_block(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PAX_AUTO_COMMIT_STATE_DIR", str(tmp_path / "state"))
    sb = _load("pax_sb_checkpoint_main_test", _SB_CHECKPOINT)
    monkeypatch.setattr(sb, "_spawn_worker", lambda payload: None)
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps(
                {
                    "session_id": "s",
                    "cwd": str(tmp_path),
                    "hook_event_name": "SessionEnd",
                }
            )
        ),
    )
    assert sb.main([]) == 0


def test_sb_checkpoint_worker_entry_decodes_payload(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PAX_AUTO_COMMIT_STATE_DIR", str(tmp_path / "state"))
    sb = _load("pax_sb_checkpoint_worker_test", _SB_CHECKPOINT)
    seen: list[dict[str, object]] = []
    monkeypatch.setattr(sb, "_worker", lambda payload: seen.append(payload))
    encoded = base64.urlsafe_b64encode(
        json.dumps({"cwd": str(tmp_path), "session_id": "s"}).encode("utf-8")
    ).decode("ascii")

    assert sb.main(["--worker", encoded]) == 0
    assert seen == [{"cwd": str(tmp_path), "session_id": "s"}]
