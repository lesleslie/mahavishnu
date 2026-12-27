"""Unit tests for ``.pax/hooks/lane-facts.py``.

The SessionStart hook injects read-only git lane facts (repo, branch,
main checkout vs linked worktree, tracked changes) as
``hookSpecificOutput.additionalContext``. It must emit facts only, stay
silent outside a git work tree, and always exit 0.
"""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_HOOK_PATH = _REPO_ROOT / ".pax" / "hooks" / "lane-facts.py"
_HOOKS_JSON = _REPO_ROOT / ".pax" / "hooks" / "hooks.json"

pytestmark = pytest.mark.unit


def _load_hook_module():
    spec = importlib.util.spec_from_file_location("lane_facts_hook", _HOOK_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    """A tmp git repo with one commit, or skip when git is unavailable."""
    if shutil.which("git") is None:
        pytest.skip("git not on PATH")
    repo = tmp_path / "demo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def test_hooks_manifest_registers_lane_facts() -> None:
    """The SessionStart manifest carries the lane-facts entry."""
    data = json.loads(_HOOKS_JSON.read_text(encoding="utf-8"))
    entries = [
        entry
        for entry in data["hooks"]
        if entry.get("event") == "session_start"
        and any(str(part).endswith("lane-facts.py") for part in entry["command"])
    ]
    assert len(entries) == 1
    assert entries[0]["timeout"] <= 5


def test_lane_facts_on_main_checkout(git_repo: Path) -> None:
    hook = _load_hook_module()
    (git_repo / "README.md").write_text("changed\n", encoding="utf-8")
    facts = hook._lane_facts(str(git_repo))
    assert facts is not None
    assert "repo=demo" in facts
    assert "branch=main" in facts
    assert "checkout=main checkout (not a linked worktree)" in facts
    assert "tracked_changes=1" in facts


def test_lane_facts_in_linked_worktree(git_repo: Path, tmp_path: Path) -> None:
    hook = _load_hook_module()
    linked = tmp_path / "agent-worktree"
    _git(git_repo, "worktree", "add", "-q", "-b", "worktree-demo", str(linked))
    facts = hook._lane_facts(str(linked))
    assert facts is not None
    assert "checkout=linked worktree" in facts
    assert "branch=worktree-demo" in facts
    assert "repo=demo" in facts


def test_lane_facts_outside_git_is_none(tmp_path: Path) -> None:
    hook = _load_hook_module()
    assert hook._lane_facts(str(tmp_path)) is None


def test_main_prints_hook_context(git_repo: Path, monkeypatch, capsys) -> None:
    hook = _load_hook_module()
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(json.dumps({"cwd": str(git_repo), "hook_event_name": "SessionStart"})),
    )
    assert hook.main() == 0
    out = json.loads(capsys.readouterr().out)
    context = out["hookSpecificOutput"]["additionalContext"]
    assert context.startswith("Lane facts at session start (read-only):")
    assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"


def test_main_prints_nothing_outside_git(tmp_path: Path, monkeypatch, capsys) -> None:
    hook = _load_hook_module()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(tmp_path)})))
    assert hook.main() == 0
    assert capsys.readouterr().out == ""
