"""Unit tests for ``.claude/hooks/agent-merge-on-end.py``.

Loads the hook as a module via ``importlib.util.spec_from_file_location``
(mirrors the pattern in
``tests/unit/test_worktree_session_isolation_hook.py``).

Per spec §4.2 the SessionEnd hook's primary skip condition (after the
``MAHAVISHNU_AUTO_MERGE`` env-var gate and the ``is_worktree`` check)
is the sticky-failure marker in ``.review-state.json``. These two
tests cover that branch:

- ``test_is_sticky_failed_true_when_stage_failed_set`` — writes a
  review-state JSON with a non-null ``stage_failed`` and asserts the
  helper returns True.
- ``test_is_sticky_failed_false_when_marker_absent_or_clean`` — same
  fixture with the field absent (clean state) and asserts False.

Two more pin the push policy (2026-11-30): the hook's argv carries
``--no-push``, so an unattended session end merges onto the local
``main`` and stops, and no force-push flag may ever appear in it.

Both tests exercise the helper directly rather than the end-to-end
``run_hook`` lifecycle (per the multi-agent review of 2026-07-20 on
the sister hook's test suite — helpers, not lifecycle paths).
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Protocol, cast

import pytest

_HOOK_PATH = (
    Path(__file__).resolve().parents[3] / ".claude" / "hooks" / "agent-merge-on-end.py"
)
_HOOKS_DIR = _HOOK_PATH.parent


class MergeHook(Protocol):
    """The hook surface these tests use.

    The hook is a script, loaded by path, so its attributes are not
    statically visible. A protocol says which of them are expected.
    """

    def is_sticky_failed(self, worktree_path: str) -> bool: ...

    def _build_invoke_argv(self, worktree_path: str) -> list[str]: ...


@pytest.fixture(autouse=True)
def _add_hooks_to_syspath() -> None:
    """``.claude/hooks/_hook_io.py`` is not a package — add its dir to sys.path.

    Mirrors the fixture in ``test_worktree_session_isolation_hook.py``.
    """
    import sys

    p = str(_HOOKS_DIR)
    if p not in sys.path:
        sys.path.insert(0, p)


@pytest.fixture
def hook_module() -> MergeHook:
    """Import the hook script as a module via importlib."""
    spec = importlib.util.spec_from_file_location("agent_merge_on_end_hook", _HOOK_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("MergeHook", module)


def _write_review_state(
    worktree_root: Path,
    *,
    stage_failed: str | None,
) -> Path:
    """Write ``.review-state.json`` with the given ``stage_failed`` field.

    Includes the minimal schema keys expected by spec §4.4 so a
    future enhancement that grows the helper (e.g. validating
    ``schema_version``) can be added without changing every call site.
    """
    payload = {
        "schema_version": 1,
        "ephemeral_branch": "test-branch",
        "base": "origin/main",
        "pre_rebase_base_sha": "b116d395",
        "stages_completed": ["stage_1_worktree"],
        "current_stage": "stage_6_cleanup",
        "stage_failed": stage_failed,
        "reviewers_invoked": [],
        "audit_log_path": None,
        "session_buddy_reflection_id": None,
    }
    target = worktree_root / ".review-state.json"
    target.write_text(json.dumps(payload))
    return target


# ── is_sticky_failed: positive case ─────────────────────────────────


def test_is_sticky_failed_true_when_stage_failed_set(
    tmp_path: Path,
    hook_module: MergeHook,
) -> None:
    """``.review-state.json`` with ``stage_failed="stage_6_cleanup"`` → True.

    Per spec §4.2 failure mode "Cleanup fails" → sticky marker →
    hook must NOT retry. This is the primary skip condition after
    the env-var gate and the ``is_worktree`` check.
    """
    _write_review_state(tmp_path, stage_failed="stage_6_cleanup")
    assert hook_module.is_sticky_failed(str(tmp_path)) is True


# ── is_sticky_failed: negative cases (absent + clean) ─────────────────


def test_is_sticky_failed_false_when_marker_absent_or_clean(
    tmp_path: Path,
    hook_module: MergeHook,
) -> None:
    """No marker file → False; clean state (stage_failed=None) → False.

    Covers both pre-merge (no marker file at all) and post-cleanup
    (marker file exists but ``stage_failed`` is null — the merge
    succeeded and cleaned up; subsequent SessionEnd calls should
    not be blocked).
    """
    # No marker file.
    assert hook_module.is_sticky_failed(str(tmp_path)) is False

    # Marker file exists but stage_failed is None.
    _write_review_state(tmp_path, stage_failed=None)
    assert hook_module.is_sticky_failed(str(tmp_path)) is False


# ── the hook merges but does not push ─────────────────────────────────


def test_invoke_argv_passes_no_push(hook_module: MergeHook) -> None:
    """The hook's argv carries ``--no-push``.

    The SessionEnd hook fires unattended, on every way a session ends,
    so it must not push to ``origin`` — that step is the operator's.
    Dropping the flag puts the push back on the unattended path, so
    this test fails if it is removed.
    """
    argv = hook_module._build_invoke_argv("/tmp/does-not-matter")

    assert "--no-push" in argv
    assert "mahavishnu.core.merge_to_main" in argv


def test_invoke_argv_carries_no_force_flags(hook_module: MergeHook) -> None:
    """No force-push flag may ever appear in the hook's argv.

    Belt-and-braces beside the decision doc's rule 2: the push command
    is a hard-coded string with no flags, and any flag in it would fail
    the multi-agent review.
    """
    argv = hook_module._build_invoke_argv("/tmp/does-not-matter")

    assert "--force" not in argv
    assert "--force-with-lease" not in argv
    assert "-f" not in argv
