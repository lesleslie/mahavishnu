"""Tests for git hook installation."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mahavishnu.core.code_index.git_hooks import (
    _HOOK_NAMES,
    _HOOK_TEMPLATES,
    HOOK_CONTENT,
    MAHAVISHNU_HEADER,
    install_hooks,
    uninstall_hooks,
)

if TYPE_CHECKING:
    from pathlib import Path


class TestInstallHooks:
    def test_creates_all_three_hooks(self, tmp_path: Path) -> None:
        installed = install_hooks(str(tmp_path))
        assert set(installed) == set(_HOOK_NAMES)

        for name in _HOOK_NAMES:
            hook = tmp_path / ".git" / "hooks" / name
            assert hook.exists()
            assert MAHAVISHNU_HEADER in hook.read_text()

    def test_makes_hooks_executable(self, tmp_path: Path) -> None:
        install_hooks(str(tmp_path))
        for name in _HOOK_NAMES:
            hook = tmp_path / ".git" / "hooks" / name
            assert hook.stat().st_mode & 0o111 != 0

    def test_refuses_unmanaged_hook(self, tmp_path: Path) -> None:
        """Raise FileExistsError when an existing hook lacks the mahavishnu header."""
        hook = tmp_path / ".git" / "hooks" / "post-commit"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text("#!/bin/sh\nsome other hook\n")

        with pytest.raises(FileExistsError, match="not managed"):
            install_hooks(str(tmp_path))

    def test_force_overwrites_unmanaged_hook(self, tmp_path: Path) -> None:
        hook = tmp_path / ".git" / "hooks" / "post-commit"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text("#!/bin/sh\nsome other hook\n")

        installed = install_hooks(str(tmp_path), force=True)
        assert "post-commit" in installed
        assert MAHAVISHNU_HEADER in hook.read_text()

    def test_idempotent_reinstall(self, tmp_path: Path) -> None:
        """Re-installing over a mahavishnu-managed hook succeeds without force."""
        first = install_hooks(str(tmp_path))
        second = install_hooks(str(tmp_path))
        assert first == second


class TestUninstallHooks:
    def test_removes_managed_hooks(self, tmp_path: Path) -> None:
        install_hooks(str(tmp_path))
        removed = uninstall_hooks(str(tmp_path))
        assert set(removed) == set(_HOOK_NAMES)

        for name in _HOOK_NAMES:
            hook = tmp_path / ".git" / "hooks" / name
            assert not hook.exists()

    def test_preserves_unmanaged_hooks(self, tmp_path: Path) -> None:
        """Unmanaged hooks must not be touched."""
        hooks_dir = tmp_path / ".git" / "hooks"
        hooks_dir.mkdir(parents=True)

        # Write an unmanaged hook
        unmanaged = hooks_dir / "post-commit"
        unmanaged.write_text("#!/bin/sh\nunmanaged hook\n")

        removed = uninstall_hooks(str(tmp_path))
        assert removed == []
        assert unmanaged.exists()

    def test_mixed_managed_and_unmanaged(self, tmp_path: Path) -> None:
        """Only mahavishnu-managed hooks are removed; unmanaged ones stay."""
        install_hooks(str(tmp_path))

        # Overwrite post-commit with unmanaged content
        hooks_dir = tmp_path / ".git" / "hooks"
        post_commit = hooks_dir / "post-commit"
        post_commit.write_text("#!/bin/sh\nunmanaged\n")

        removed = uninstall_hooks(str(tmp_path))
        # post-commit is no longer managed, so it should NOT be removed
        assert "post-commit" not in removed
        assert post_commit.exists()
        # post-merge and post-rewrite should still be removed
        assert "post-merge" in removed
        assert "post-rewrite" in removed
        assert not (hooks_dir / "post-merge").exists()
        assert not (hooks_dir / "post-rewrite").exists()

    def test_nonexistent_repo(self, tmp_path: Path) -> None:
        """No hooks dir means nothing to remove."""
        removed = uninstall_hooks(str(tmp_path))
        assert removed == []


class TestHookContent:
    def test_is_valid_shell_script(self) -> None:
        assert HOOK_CONTENT.startswith("#!/bin/sh")

    def test_contains_mahavishnu_header(self) -> None:
        assert MAHAVISHNU_HEADER in HOOK_CONTENT

    def test_pre_commit_invokes_secret_audit(self) -> None:
        """pre-commit hook guards against hardcoded *_KEY/*_TOKEN/*_SECRET.

        Enforces docs/decisions/2026-08-24-bodai-mcp-routing-pattern.md §1.
        The script path is guarded with -f so repos without the audit
        script can still install without breaking. The audit's exit code
        must be propagated via `|| exit 1` so a violation blocks the
        commit — the surrounding `if [ -f ... ]; then ... fi` would
        otherwise swallow the exit code.
        """
        pre_commit = _HOOK_TEMPLATES["pre-commit"]
        assert pre_commit.startswith("#!/bin/sh")
        assert MAHAVISHNU_HEADER in pre_commit
        assert "scripts/audit_no_secrets_in_mcp.py" in pre_commit
        # Guard clause so non-mahavishnu repos don't break on install
        assert '[ -f "scripts/audit_no_secrets_in_mcp.py" ]' in pre_commit
        # Audit's non-zero exit must propagate (otherwise the if swallows it)
        assert "|| exit 1" in pre_commit

    def test_pre_commit_invokes_doc_frontmatter_audit(self) -> None:
        """pre-commit hook validates doc frontmatter conformance.

        The plan-index renderer silently skips a file whose frontmatter is
        absent or unparsable, so a decision could vanish from
        PLAN_INDEX.md with no error anywhere. The gate is guarded with -f
        so repos without the audit script can still install, and the
        audit's exit code must propagate via `|| exit 1`.
        """
        pre_commit = _HOOK_TEMPLATES["pre-commit"]
        assert "scripts/audit_doc_frontmatter.py" in pre_commit
        assert '[ -f "scripts/audit_doc_frontmatter.py" ]' in pre_commit
        assert "|| exit 1" in pre_commit

    def test_pre_commit_invokes_adapter_naming_audit_report_only(self) -> None:
        """pre-commit runs the per-repo adapter naming report."""
        pre_commit = _HOOK_TEMPLATES["pre-commit"]
        assert "scripts/audit_adapter_naming.py" in pre_commit
        assert "--report-only" in pre_commit
        assert '--repos "$(basename "$(pwd)")"' in pre_commit

    def test_pre_commit_guards_against_deleting_protected_files(self) -> None:
        """pre-commit hook blocks deletion of tracked LICENSE/guidance files.

        The guard moved here from the global ``~/.git-hooks/pre-commit``
        (2026-11-15) when the fleet consolidated on one hook location
        per repo: ``<repo>/.git/hooks``. A commit that deletes a
        protected file must fail rather than land silently.
        """
        pre_commit = _HOOK_TEMPLATES["pre-commit"]
        assert "git diff --cached --diff-filter=D --name-only" in pre_commit
        for protected in ("LICENSE", "COPYING", "NOTICE"):
            assert protected in pre_commit
        assert "exit 1" in pre_commit

    def test_pre_commit_scopes_secrets_audit_to_the_repo(self) -> None:
        """The secrets audit is passed the repo root, not left on its default.

        ``audit_no_secrets_in_mcp.py`` scans ``~/Projects`` when
        given no arguments, which took 103 s per commit. Passing
        ``$(pwd)`` scopes the scan to the repo being committed to.
        """
        pre_commit = _HOOK_TEMPLATES["pre-commit"]
        assert 'audit_no_secrets_in_mcp.py "$(pwd)"' in pre_commit
