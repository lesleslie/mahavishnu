"""Install/uninstall git hooks for automatic code graph indexing."""

from __future__ import annotations

from pathlib import Path
import stat

# Post-event hooks run the code-graph indexer.
# Skip worktrees: the worktree path isn't registered in ecosystem.yaml
# (which only lists canonical repo roots), and the index should reflect
# canonical main-branch state, not transient feature-branch work.
# Detection: a linked worktree's --git-dir differs from the main
# checkout's --git-common-dir; the main checkout sees them equal.
HOOK_CONTENT = """#!/bin/sh
# Managed by mahavishnu index install-hooks
# Remove with: mahavishnu index uninstall-hooks <path>
GIT_DIR=$(git rev-parse --git-dir 2>/dev/null)
GIT_COMMON_DIR=$(git rev-parse --git-common-dir 2>/dev/null)
if [ -n "$GIT_DIR" ] && [ -n "$GIT_COMMON_DIR" ] && [ "$GIT_DIR" != "$GIT_COMMON_DIR" ]; then
    exit 0
fi
mahavishnu index repo --trigger git-event "$(pwd)" &
"""

# Pre-commit hook guards against hardcoded *_KEY / *_TOKEN / *_SECRET literals
# landing in any .mcp.json. No-op when the audit script is absent (so other
# repos without scripts/audit_no_secrets_in_mcp.py can still install hooks).
# `|| exit 1` propagates the audit's exit code so a violation blocks the commit.
# Phase 2 gate (Plan Task 2.2): findings.md ≤ 250 lines + validate_findings.py
# integrity check. Both gates are skipped when their inputs don't exist yet
# (early repo state) so other repos without the audit can still install.
PRE_COMMIT_CONTENT = """#!/bin/sh
# Managed by mahavishnu index install-hooks
# Remove with: mahavishnu index uninstall-hooks <path>
# Enforces docs/decisions/2026-08-24-bodai-mcp-routing-pattern.md §1.
#
# Scope: these are cheap, repo-scoped gates. The full quality suite is
# the merge gate (``crackerjack run -v -f``; see
# mahavishnu/core/merge_to_main.py) and is deliberately NOT run per
# commit.
#
# License-deletion guard. Moved here from the global ~/.git-hooks
# pre-commit (2026-11-15) when the fleet consolidated on one hook
# location per repo: <repo>/.git/hooks.
PROTECTED_FILES="LICENSE COPYING NOTICE README.md CLAUDE.md AGENTS.md"
DELETED=$(git diff --cached --diff-filter=D --name-only)
if [ -n "$DELETED" ]; then
    for protected in $PROTECTED_FILES; do
        if echo "$DELETED" | grep -qx "$protected"; then
            echo "BLOCKED: refusing to delete tracked $protected" >&2
            echo "If the deletion is intentional, re-run with: git commit --no-verify" >&2
            exit 1
        fi
    done
fi
if [ -f "scripts/audit_no_secrets_in_mcp.py" ]; then
    python3 scripts/audit_no_secrets_in_mcp.py "$(pwd)" || exit 1
fi
# Version stamp gate (2026-11-16). A release bumps `version` in
# pyproject.toml; every doc surface that carries a version claim has to move
# with it. When it does not, the repo's own version-consistency guard fails
# on the freshly-bumped main -- so the release commit is red on the branch
# the next release starts from, and the drift stays invisible until someone
# reads the failing test. The release path does not re-stamp, so the stamp
# has to be part of the commit that bumps the version.
# Repos that keep version claims provide scripts/stamp_version.py; it
# rewrites them from pyproject and stages the result. No-op in repos without
# that script.
# `-I` runs the script in isolated mode, which takes its own directory off
# sys.path — otherwise a sibling file in scripts/ named re.py or subprocess.py
# would shadow the standard library module the stamper imports.
if [ -f "scripts/stamp_version.py" ]; then
    python3 -I scripts/stamp_version.py --stage "$(pwd)" || exit 1
fi
# TYPE_CHECKING → runtime reference gate (2026-08-31). Catches the latent
# bug class where `from __future__ import annotations` + `if TYPE_CHECKING:`
# imports a name that's then referenced at runtime, causing NameError.
# Skipped when the audit script isn't present (early repo state).
if [ -f "scripts/audit_type_checking_runtime_refs.py" ]; then
    python3 scripts/audit_type_checking_runtime_refs.py "$(pwd)" || exit 1
fi
# Doc frontmatter gate (2026-11-05). The plan-index renderer silently skips
# a file whose frontmatter is absent or unparsable, so a decision could
# vanish from PLAN_INDEX.md with no error anywhere. This audit validates the
# schema-governed stores (docs/schemas/document-frontmatter-v1.md).
# Skipped when the audit script isn't present (other repos).
if [ -f "scripts/audit_doc_frontmatter.py" ]; then
    python3 scripts/audit_doc_frontmatter.py --repo-root "$(pwd)" || exit 1
fi
# Phase 2 gate: findings.md ≤ 250 lines + validate_findings.py
if [ -f "docs/audit-inventory/findings.md" ] && [ -f "scripts/validate_findings.py" ]; then
    test "$(wc -l < docs/audit-inventory/findings.md)" -le 250 || { echo "findings.md exceeds 250-line budget"; exit 1; }
    python3 scripts/validate_findings.py docs/audit-inventory/findings.md || exit 1
fi
# Execution index freshness gate (2026-12-05). The tracked execution index
# is a generated document, and the merge gate checks it -- but only on the
# merge path. A commit that lands on the branch directly never passes
# through that path, so the corpus can grow under the document with
# nothing noticing: on 2026-12-05 the document named 134 corpus documents
# while the corpus held 137, two open plans were missing from it, and four
# tracked tests were red on main. The check is read-only -- --check never
# writes -- and it names the fix when it fails.
#
# The repo's own venv is preferred: the check must run the generator in
# THIS checkout, not an installed copy of it, or it would judge the
# corpus under rules the checkout does not use.
if [ -f "scripts/regenerate_execution_index.py" ]; then
    EI_PYTHON=python3
    if [ -x ".venv/bin/python" ]; then
        EI_PYTHON=".venv/bin/python"
    fi
    "$EI_PYTHON" -I scripts/regenerate_execution_index.py --check || exit 1
fi
# The plan index is a SECOND generated index over the same corpus, and it
# had the same exposure with even less protection: nothing on the merge
# path called its --check, and no test asserted it. It drifted the moment
# a corpus document was added, and only a human running the check by hand
# noticed. The same gate, for the same reason.
if [ -f "scripts/regenerate_plan_index.py" ]; then
    PI_PYTHON=python3
    if [ -x ".venv/bin/python" ]; then
        PI_PYTHON=".venv/bin/python"
    fi
    "$PI_PYTHON" -I scripts/regenerate_plan_index.py --check || exit 1
fi
# Adapter naming convention (Plan 6 Phase 8): report-only per-repo check
# so residue is visible on every commit. The fleet job runs the enforcing
# form across every in-scope repository.
if [ -f "scripts/audit_adapter_naming.py" ] && [ -f "settings/ecosystem.yaml" ]; then
    AN_PYTHON=python3
    if [ -x ".venv/bin/python" ]; then
        AN_PYTHON=".venv/bin/python"
    fi
    "$AN_PYTHON" -I scripts/audit_adapter_naming.py --report-only --repos "$(basename "$(pwd)")" || exit 1
fi
"""

MAHAVISHNU_HEADER = "# Managed by mahavishnu index install-hooks"

_HOOK_NAMES = ("post-commit", "post-merge", "post-rewrite", "pre-commit")

# Map each hook to its template content.
_HOOK_TEMPLATES: dict[str, str] = {
    "post-commit": HOOK_CONTENT,
    "post-merge": HOOK_CONTENT,
    "post-rewrite": HOOK_CONTENT,
    "pre-commit": PRE_COMMIT_CONTENT,
}


def install_hooks(repo_path: str, force: bool = False) -> list[str]:
    """Install post-commit, post-merge, and post-rewrite hooks.

    Args:
        repo_path: Absolute path to a git repository.
        force: Overwrite existing hooks that are not managed by mahavishnu.

    Returns:
        List of installed hook names.

    Raises:
        FileExistsError: A hook already exists and is not mahavishnu-managed
            (unless *force* is True).
    """
    hooks_dir = Path(repo_path) / ".git" / "hooks"
    installed: list[str] = []

    for hook_name in _HOOK_NAMES:
        hook_file = hooks_dir / hook_name
        hooks_dir.mkdir(parents=True, exist_ok=True)

        if hook_file.exists() and not force:
            content = hook_file.read_text()
            if MAHAVISHNU_HEADER not in content:
                raise FileExistsError(
                    f"Hook {hook_name} exists but is not managed by mahavishnu. "
                    f"Use --force to overwrite."
                )

        hook_file.write_text(_HOOK_TEMPLATES[hook_name])
        hook_file.chmod(
            hook_file.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
        )
        installed.append(hook_name)

    return installed


def uninstall_hooks(repo_path: str) -> list[str]:
    """Remove only mahavishnu-managed hooks.

    Args:
        repo_path: Absolute path to a git repository.

    Returns:
        List of removed hook names.  Unmanaged hooks are left untouched.
    """
    hooks_dir = Path(repo_path) / ".git" / "hooks"
    removed: list[str] = []

    for hook_name in _HOOK_NAMES:
        hook_file = hooks_dir / hook_name
        if hook_file.exists():
            content = hook_file.read_text()
            if MAHAVISHNU_HEADER in content:
                hook_file.unlink()
                removed.append(hook_name)

    return removed
