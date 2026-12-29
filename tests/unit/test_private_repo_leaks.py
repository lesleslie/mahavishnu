"""Guard against proprietary repository names reaching a published artifact.

Mahavishnu publishes to PyPI and its repository is public on GitHub, so a
proprietary project name in a tracked file leaves the operator's private
fleet: it ships in the source distribution, and it is visible in the
repository's current tree.

The names are not recorded here. A guard that listed the private
repositories would publish the very names it exists to withhold, so the
list lives outside every repository, in
``~/.local/state/mahavishnu/private-repos.txt`` (or the
``BODAI_PRIVATE_REPOS`` environment variable). With no list there is
nothing to look for and the guard is inactive -- a fresh machine has no
private repositories to protect.

Dated records that are *about* a proprietary subject may retain a name.
That is no longer a directory-wide amnesty: a tracked file outside the
explicit path allowlist fails the guard even when it sits in a dated
directory, and a new record that carries a name must be added to the
allowlist deliberately.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess

import pytest

from tests.unit._tracked_file_scan import committable_files, read_text

REPO_ROOT = Path(__file__).resolve().parents[2]

LIST_ENV_VAR = "BODAI_PRIVATE_REPOS"
LIST_PATH = Path.home() / ".local/state/mahavishnu/private-repos.txt"

#: Directories under ``docs/`` that hold dated records.
DATED_HISTORY_DIRS = frozenset(
    {
        "adr",
        "analysis",
        "audit-inventory",
        "audits",
        "decisions",
        "feature-tracking",
        "followups",
        "legal",
        "plans",
        "proposals",
        "reports",
        "reviews",
        "specs",
    }
)

#: Dated documents that live outside any dated directory.
DATED_HISTORY_DOCS = frozenset(
    {
        "CHANGELOG.md",
        "docs/archive-index.md",
        "docs/security/PHASE_1_SECURITY_VERIFICATION.md",
    }
)

#: A document whose file name opens with an ISO date is a dated record.
DATED_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}-")

#: Dated records allowed to retain a proprietary name. Paths only -- never
#: a name, which would publish what the guard withholds. A path outside
#: this set fails even inside a dated-history directory, so the directory
#: exemptions above are not a general amnesty.
ALLOWED_DATED_RECORD_PATHS = frozenset(
    {
        "CHANGELOG.md",
        "docs/adr/0016-multi-agent-review.md",
        "docs/adr/0016-scapy-mcp-integration.md",
        "docs/archive-index.md",
        "docs/audit-inventory/2026-11-28-doc-contradiction-audit.md",
        "docs/audit-inventory/scapy-enrichment-baseline.json",
        "docs/audits/2026-12-27-adapter-naming-test-review.md",
        "docs/decisions/2026-08-24-bodai-mcp-routing-pattern.md",
        "docs/decisions/2026-11-15-per-repo-git-hooks.md",
        "docs/decisions/2026-11-23-adapter-naming-convention.md",
        "docs/decisions/2026-12-14-pax-only-worker-surfaces.md",
        "docs/decisions/README.md",
        "docs/feature-tracking/scapy-mcp-enrichment.md",
        "docs/legal/GDPR_POSTURE.md",
        "docs/plans/2026-11-07-mcp-profile-groups-and-shared-llm-egress.md",
        "docs/plans/2026-11-23-oneiric-adapter-naming-convention.md",
        "docs/plans/2026-11-23-private-product-doc-relocation.md",
        "docs/plans/2026-11-28-fleet-python-3.15-rollout.md",
        "docs/plans/2026-12-24-scapy-mcp-enrichment-wiring.md",
        "docs/reports/c6a-client-surface-audit.md",
        "docs/reports/c6a-mahavishnu-adoption-audit.md",
        "docs/reports/ecosystem-docs-audit.md",
        "docs/reports/ecosystem-docs-cleanup-candidates.md",
        "docs/reports/ecosystem-docs-inventory.md",
        "docs/reports/worktree-manage-audit.md",
        "docs/security/PHASE_1_SECURITY_VERIFICATION.md",
    }
)


def _private_names() -> tuple[str, ...]:
    """The proprietary repository names to look for, lowercased."""
    raw = os.environ.get(LIST_ENV_VAR, "")
    if not raw.strip() and LIST_PATH.is_file():
        raw = LIST_PATH.read_text()
    names = [chunk.strip().lower() for chunk in re.split(r"[,\n]", raw)]
    return tuple(name for name in names if name)


def _require_private_names() -> tuple[str, ...]:
    """The names to look for, skipping when no catalog is configured."""
    names = _private_names()
    if not names:
        pytest.skip(
            f"no proprietary repository list at {LIST_PATH} and "
            f"{LIST_ENV_VAR} is unset -- the guard is inactive"
        )
    return names


def _is_dated_record(path: Path, root: Path = REPO_ROOT) -> bool:
    """Whether a path is a dated record, which the live rule exempts."""
    relative = path.relative_to(root)
    parts = relative.parts
    if relative.as_posix() in DATED_HISTORY_DOCS:
        return True
    if len(parts) > 2 and parts[0] == "docs" and parts[1] in DATED_HISTORY_DIRS:
        return True
    return bool(DATED_NAME.match(parts[-1]))


def _named_files(names: tuple[str, ...], root: Path = REPO_ROOT) -> dict[str, str]:
    """Committable files carrying a proprietary name, by path and why.

    A file's own path counts as a hit. A name in a directory listing or
    a search result is as visible as a name in the prose, and the
    ``git ls-files`` output is what a reader sees first. No dated-record
    exemption is applied here; each check decides which records it allows.
    """
    found: dict[str, str] = {}
    for path in committable_files(root):
        relative = path.relative_to(root)
        named_part = next(
            (
                part
                for part in relative.parts
                if any(name in part.lower() for name in names)
            ),
            None,
        )
        if named_part is not None:
            found[relative.as_posix()] = f"path component {named_part!r}"
            continue
        text = read_text(path)
        if text is None:
            continue
        hit_lines = [
            line_number
            for line_number, line in enumerate(text.lower().splitlines(), start=1)
            if any(name in line for name in names)
        ]
        if hit_lines:
            found[relative.as_posix()] = f"lines {hit_lines}"
    return found


def _violations(names: tuple[str, ...], root: Path = REPO_ROOT) -> dict[str, str]:
    """Live tracked files carrying a proprietary name, by file and why."""
    return {
        relative: reason
        for relative, reason in _named_files(names, root).items()
        if not _is_dated_record(root / relative, root)
    }


def _unallowlisted_violations(
    names: tuple[str, ...], root: Path = REPO_ROOT
) -> dict[str, str]:
    """Tracked files carrying a proprietary name outside the path allowlist."""
    return {
        relative: reason
        for relative, reason in _named_files(names, root).items()
        if relative not in ALLOWED_DATED_RECORD_PATHS
    }


def test_no_live_tracked_file_names_a_proprietary_repository() -> None:
    """No proprietary project name may appear in a live tracked file."""
    # req: REQ-PRIVSCRUB-001, REQ-PRIVSCRUB-003, REQ-DOCRELOC-001, REQ-DOCRELOC-003
    names = _require_private_names()
    violations = _violations(names)
    assert violations == {}, (
        "proprietary repository names in live tracked files (move them to "
        "the per-machine catalog, or exempt the path as a dated record): "
        f"{violations}"
    )


def test_only_allowlisted_dated_records_name_a_proprietary_repository() -> None:
    """Only the named dated records may carry a proprietary name.

    The directory exemptions in ``_is_dated_record`` do not apply here: a
    new file in a dated directory that carries a name is a violation until
    the record is deliberately added to the allowlist.
    """
    # req: REQ-DOCRELOC-001, REQ-PRIVSCRUB-001
    names = _require_private_names()
    violations = _unallowlisted_violations(names)
    assert violations == {}, (
        "proprietary repository names in tracked files outside the dated-record "
        f"allowlist: {violations}"
    )


def test_dated_record_allowlist_names_only_existing_dated_records() -> None:
    """Every allowed path is a dated record that exists in the tree."""
    tracked = {
        path.relative_to(REPO_ROOT).as_posix() for path in committable_files(REPO_ROOT)
    }
    missing = sorted(ALLOWED_DATED_RECORD_PATHS - tracked)
    assert missing == [], f"allowlisted paths not in the tree: {missing}"
    not_dated = sorted(
        relative
        for relative in ALLOWED_DATED_RECORD_PATHS
        if not _is_dated_record(REPO_ROOT / relative)
    )
    assert not_dated == [], f"allowlisted paths that are not dated records: {not_dated}"


def test_dated_record_allowlist_holds_paths_not_proprietary_names() -> None:
    """The allowlist must not re-publish a proprietary name."""
    names = _require_private_names()
    named = sorted(
        relative
        for relative in ALLOWED_DATED_RECORD_PATHS
        if any(name in relative.lower() for name in names)
    )
    assert named == [], (
        f"allowlisted paths that themselves carry a proprietary name: {named}"
    )


SYNTHETIC_PRIVATE_NAME = "synthetic-proprietary-repo"


def _make_git_repo(root: Path, files: dict[str, str]) -> None:
    """Initialise a throwaway repository containing the given files."""
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for relative, content in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def test_unallowlisted_dated_record_carrying_a_name_is_a_violation(
    tmp_path: Path,
) -> None:
    """A dated record not on the allowlist fails the tightened check."""
    _make_git_repo(
        tmp_path,
        {
            "docs/adr/2026-01-01-new-decision.md": (
                f"mentions {SYNTHETIC_PRIVATE_NAME}\n"
            )
        },
    )
    assert _unallowlisted_violations((SYNTHETIC_PRIVATE_NAME,), tmp_path) == {
        "docs/adr/2026-01-01-new-decision.md": "lines [1]"
    }


def test_allowlisted_dated_record_may_carry_a_name(tmp_path: Path) -> None:
    """An allowlisted dated record is permitted to name the repository."""
    _make_git_repo(
        tmp_path,
        {"CHANGELOG.md": f"shipped {SYNTHETIC_PRIVATE_NAME}\n"},
    )
    assert _unallowlisted_violations((SYNTHETIC_PRIVATE_NAME,), tmp_path) == {}
    assert _violations((SYNTHETIC_PRIVATE_NAME,), tmp_path) == {}


def test_live_file_outside_the_allowlist_is_still_a_violation(
    tmp_path: Path,
) -> None:
    """A live tracked file carrying a name fails both checks."""
    _make_git_repo(
        tmp_path,
        {"mahavishnu/core/example.py": f"NAME = {SYNTHETIC_PRIVATE_NAME!r}\n"},
    )
    expected = {"mahavishnu/core/example.py": "lines [1]"}
    assert _violations((SYNTHETIC_PRIVATE_NAME,), tmp_path) == expected
    assert _unallowlisted_violations((SYNTHETIC_PRIVATE_NAME,), tmp_path) == expected


def test_tracked_path_component_naming_a_repository_is_a_violation(
    tmp_path: Path,
) -> None:
    """A name in a tracked path is as visible as a name in prose."""
    relative = f"docs/reports/c6a-{SYNTHETIC_PRIVATE_NAME}-audit.md"
    _make_git_repo(tmp_path, {relative: "clean\n"})
    assert _unallowlisted_violations((SYNTHETIC_PRIVATE_NAME,), tmp_path) == {
        relative: f"path component 'c6a-{SYNTHETIC_PRIVATE_NAME}-audit.md'"
    }
