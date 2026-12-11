"""Guard against drift between the Mahavishnu registry files.

settings/ecosystem.yaml is the canonical repository manifest (read by
load_repos() at mahavishnu/core/bootstrap.py:187). settings/repos.yaml was a
legacy second copy of the same catalog; it was retired on 2026-11-22 because
nothing reads it and its presence invited two files with the same name and
incompatible schemas to be mistaken for each other.

These assertions exist because the two files diverged silently for four
months: canonical held 8 repos while the legacy file held 32, so 24
repositories were invisible to list_repos, role-based routing, and tag
sweeps while both files looked authoritative.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SETTINGS_DIR = REPO_ROOT / "settings"
ECOSYSTEM_PATH = SETTINGS_DIR / "ecosystem.yaml"

NEW_SERVERS = ("archive-org-mcp", "medium-mcp", "scapy-mcp")


def _git_committable_files() -> list[Path]:
    """Files git would let you commit, as absolute paths.

    The guard scans this set rather than the raw filesystem. A
    filesystem walk reaches into archives, virtualenvs and caches --
    every one of them is gitignored, and each is a chance for the
    guard to fail on content nobody can commit. A tracked file that
    matches an ignore rule is still listed, because git would accept
    a commit of it.

    ``--others --exclude-standard`` adds the new untracked files a
    developer is about to stage, so a reintroduced reference is caught
    before it is committed rather than after.
    """
    completed = subprocess.run(
        [
            "git",
            "ls-files",
            "--cached",
            "--others",
            "--exclude-standard",
            "-z",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        check=True,
        text=True,
    )
    return [REPO_ROOT / name for name in completed.stdout.split("\0") if name]


def _load(path: Path) -> dict[str, Any]:
    with path.open() as handle:
        return yaml.safe_load(handle)


def _repos(path: Path) -> list[dict[str, Any]]:
    return _load(path)["repos"]


def _names(path: Path) -> set[str]:
    return {repo["name"] for repo in _repos(path)}


def _role_names(path: Path) -> set[str]:
    return {role["name"] for role in _load(path).get("roles", [])}


def _publish_block_repos() -> list[str]:
    """Every repo that declares a publish block, by name.

    The set is read from the per-machine catalog rather than hardcoded.
    A tracked list of the private repositories would publish the very
    names the catalog exists to withhold.
    """
    if not ECOSYSTEM_PATH.exists():
        return []
    return sorted(
        repo["name"] for repo in _repos(ECOSYSTEM_PATH) if "publish" in repo
    )


@pytest.mark.unit
class TestNewServerRegistration:
    """The three new MCP servers must be registered in the canonical manifest."""

    @pytest.mark.parametrize("server_name", NEW_SERVERS)
    def test_new_server_is_registered(self, server_name: str) -> None:
        assert server_name in _names(ECOSYSTEM_PATH)


@pytest.mark.unit
class TestRegistryIntegrity:
    """Structural invariants over the canonical manifest."""

    def test_every_path_exists(self) -> None:
        """A registered repo whose path is gone will fail routing at runtime."""
        missing = [
            (repo["name"], repo["path"])
            for repo in _repos(ECOSYSTEM_PATH)
            if not Path(repo["path"]).expanduser().is_dir()
        ]
        assert missing == [], f"registered paths do not exist: {missing}"

    def test_every_role_is_in_taxonomy(self) -> None:
        """A repo with an unknown role matches no routing filter and is silently
        unreachable — it neither errors nor appears in role-scoped sweeps."""
        taxonomy = _role_names(ECOSYSTEM_PATH)
        offenders = {
            repo["name"]: repo["role"]
            for repo in _repos(ECOSYSTEM_PATH)
            if repo.get("role") not in taxonomy
        }
        assert offenders == {}, f"roles absent from taxonomy: {offenders}"

    def test_example_template_points_at_canonical_manifest(self) -> None:
        """The shipped example must resolve the canonical manifest.

        A fresh install copies settings/mahavishnu.yaml.example over
        settings/mahavishnu.yaml. If the example names a different manifest
        than the runtime reads, the install starts against the wrong file —
        and since settings/repos.yaml was retired on 2026-11-22, against a
        file that no longer exists.
        """
        example = SETTINGS_DIR / "mahavishnu.yaml.example"
        data = yaml.safe_load(example.read_text())
        assert data["repos_path"] == "settings/ecosystem.yaml"

    def test_no_credentials_in_registry(self) -> None:
        """No api_key/token/secret/password/private_key fields in any manifest entry."""
        secret_keys = {"api_key", "token", "secret", "password", "private_key"}
        data = yaml.safe_load(ECOSYSTEM_PATH.read_text())
        # Walk all entries and assert no secret keys.
        for entry in data.get("repos") or []:
            assert not (set(entry.keys()) & secret_keys), entry


@pytest.mark.unit
class TestMigrationOutcome:
    """Post-migration invariants on the canonical manifest."""

    def test_entry_count_is_thirty_seven(self) -> None:
        # Bumped 36 → 37 when dhara was added to the canonical manifest (see
        # settings/ecosystem.yaml). Renamed the test method in lockstep.
        # Bumped 35 → 36 when a private GitLab repo was added to the
        # canonical manifest with a publish block (see
        # settings/ecosystem.yaml). Renamed the test method in lockstep.
        assert len(_repos(ECOSYSTEM_PATH)) == 37, (
            "update pinned count to match current canonical manifest"
        )

    def test_no_duplicate_names(self) -> None:
        names = [repo["name"] for repo in _repos(ECOSYSTEM_PATH)]
        duplicates = {name for name in names if names.count(name) > 1}
        assert duplicates == set(), f"duplicate names: {sorted(duplicates)}"

    def test_entries_are_sorted_by_name(self) -> None:
        names = [repo["name"] for repo in _repos(ECOSYSTEM_PATH)]
        assert names == sorted(names)

    def test_session_buddy_role_conflict_resolved_to_builder(self) -> None:
        """The canonical manifest is the single authority for the role."""
        entry = next(
            repo for repo in _repos(ECOSYSTEM_PATH) if repo["name"] == "session-buddy"
        )
        assert entry["role"] == "builder"

    def test_mcp_field_present_on_every_mcp_repo(self) -> None:
        offenders = [
            repo["name"]
            for repo in _repos(ECOSYSTEM_PATH)
            if repo["name"].endswith("-mcp") and "mcp" not in repo
        ]
        assert offenders == [], f"*-mcp repos missing the mcp: field: {offenders}"

    def test_every_entry_has_required_keys(self) -> None:
        required = {"name", "package", "path", "role", "tags", "description", "status"}
        offenders = {
            repo.get("name", "<unnamed>"): sorted(required - repo.keys())
            for repo in _repos(ECOSYSTEM_PATH)
            if not required <= repo.keys()
        }
        assert offenders == {}, f"entries missing required keys: {offenders}"

    # Repos that publish to a private GitLab PyPI registry carry a publish
    # block, and crackerjack's PublishSettings resolution layer reads it
    # when BODAI_ECOSYSTEM_CONFIG points at this file. The repos are named
    # in the per-machine catalog rather than here: naming them in a tracked
    # file would publish the private repositories the catalog withholds.
    # Every publish block is checked instead, whichever repo owns it.
    @pytest.mark.parametrize("repo_name", _publish_block_repos())
    def test_private_gitlab_repos_have_publish_block(self, repo_name: str) -> None:
        entry = next(
            repo for repo in _repos(ECOSYSTEM_PATH) if repo["name"] == repo_name
        )
        assert "publish" in entry, (
            f"{repo_name} must declare a publish: block (private GitLab PyPI registry)"
        )
        publish = entry["publish"]
        assert "url" in publish, f"{repo_name}.publish missing url key"
        assert "token_env" in publish, f"{repo_name}.publish missing token_env key"


@pytest.mark.unit
class TestRepoCLICatalogSource:
    """repo_cli must read the canonical manifest, not the deprecated legacy file."""

    def test_catalog_path_is_canonical(self) -> None:
        from mahavishnu.cli.repo_cli import REPOS_CATALOG_PATH

        assert Path("settings/ecosystem.yaml") == REPOS_CATALOG_PATH

    def test_catalog_resolves_a_migrated_repo(self) -> None:
        """raindropio-mcp was stranded in the legacy file; repo_cli must now see it."""
        from mahavishnu.cli.repo_cli import _load_catalog

        catalog = _load_catalog()
        assert "raindropio-mcp" in catalog or any(
            "raindropio-mcp" in str(key) for key in catalog
        )


@pytest.mark.unit
class TestLegacyFileRetired:
    """settings/repos.yaml was retired on 2026-11-22 and must not come back."""

    def test_legacy_file_is_gone(self) -> None:
        """Neither the manifest nor its example template may exist.

        The file was functionally dead, but the config validator's
        ConfigurationWizard could still write it, and a second copy of the
        catalog under a name that also exists in another repository is the
        confusion this retirement removes.
        """
        assert not (SETTINGS_DIR / "repos.yaml").exists()
        assert not (SETTINGS_DIR / "repos.yaml.example").exists()

    LIVE_SOURCE_DIRS = ("mahavishnu", "settings", "monitoring", "scripts", ".claude")
    LIVE_DOC_DIR = "docs"
    SOURCE_SUFFIXES = frozenset({".py", ".yaml", ".yml"})
    MARKDOWN_SUFFIXES = frozenset({".md"})

    # The date the file was retired. A mention is only excused when it
    # carries this date, so a reintroduction -- a restored fallback
    # branch, an error message pointing at the old file -- cannot borrow
    # the vocabulary of a retirement note to pass.
    RETIREMENT_DATE = "2026-11-22"

    # Directories that hold dated records: ADRs, dated plans, dated
    # reviews and audits. They describe what was true at the time and
    # are left alone.
    DATED_HISTORY_DIRS = frozenset(
        {
            "adr",
            "analysis",
            "audit-inventory",
            "feature-tracking",
            "followups",
            "plans",
            "proposals",
            "reviews",
        }
    )

    # Dated records that do not live under a dated directory.
    HISTORY_DOCUMENTS = frozenset(
        {
            "CHANGELOG.md",
            "docs/security/PHASE_1_SECURITY_VERIFICATION.md",
        }
    )

    # Archived trees hold dated records by nature. An archive is not
    # live documentation even when a file inside it is tracked, so the
    # archive is excluded on its own terms rather than only because
    # git happens to ignore most of it.
    ARCHIVED_DIR_NAMES = frozenset({".archive", "archive"})

    def _live_source_files(self) -> list[Path]:
        """Source files an operator or an agent reads to decide what to run."""
        files: list[Path] = []
        for path in _git_committable_files():
            relative = path.relative_to(REPO_ROOT)
            if not relative.parts or relative.parts[0] not in self.LIVE_SOURCE_DIRS:
                continue
            if path.suffix not in self.SOURCE_SUFFIXES:
                continue
            files.append(path)
        return files

    def _live_doc_files(self) -> list[Path]:
        """Live documentation, excluding the dated records."""
        files: list[Path] = []
        for path in _git_committable_files():
            relative = path.relative_to(REPO_ROOT)
            if not relative.parts or relative.parts[0] != self.LIVE_DOC_DIR:
                continue
            if path.suffix not in self.MARKDOWN_SUFFIXES:
                continue
            if relative.as_posix() in self.HISTORY_DOCUMENTS:
                continue
            if self.DATED_HISTORY_DIRS & set(relative.parts):
                continue
            if self.ARCHIVED_DIR_NAMES & set(relative.parts):
                continue
            files.append(path)
        return files

    def test_live_code_does_not_reference_the_retired_manifest(self) -> None:
        """No live source may name the retired manifest outside a retirement note.

        The filename survives only where it is explained, and the
        explanation carries the date it was retired. A mention without
        the date is a live instruction: a docstring promising a fallback
        that no longer exists, or an error message sending an operator
        to a file that is gone.
        """
        offenders: list[str] = []
        for path in self._live_source_files():
            text = path.read_text(errors="replace")
            for lineno, line in enumerate(text.splitlines(), 1):
                if "repos.yaml" not in line:
                    continue
                if self.RETIREMENT_DATE in line:
                    continue
                rel = path.relative_to(REPO_ROOT)
                offenders.append(f"{rel}:{lineno}: {line.strip()}")
        assert offenders == [], (
            "live references to the retired manifest:\n" + "\n".join(offenders)
        )

    def test_live_documentation_does_not_reference_the_retired_manifest(self) -> None:
        """Live documentation must not send a reader to the retired file.

        A dated record may mention it; an operator-facing document that
        tells someone to configure ``settings/repos.yaml`` sends them to
        a file that no longer exists, and the server ignores it.
        """
        offenders: list[str] = []
        for path in self._live_doc_files():
            text = path.read_text(errors="replace")
            if "repos.yaml" not in text:
                continue
            if self.RETIREMENT_DATE in text:
                continue
            rel = path.relative_to(REPO_ROOT)
            offenders.append(str(rel))
        assert offenders == [], (
            "live documentation references the retired manifest:\n"
            + "\n".join(offenders)
        )

    def test_the_scan_covers_only_files_git_would_commit(self) -> None:
        """The scan must not reach into ignored trees.

        A raw filesystem walk reaches into archives, virtualenvs and
        caches. Every one of those is gitignored, and each is a chance
        for the guard to fail on content nobody can commit -- a
        mis-encoded byte in a vendored package once took the whole
        guard down with a UnicodeDecodeError.

        ``git check-ignore`` consults the index, so it reports an
        untracked ignored path and stays silent about a tracked one.
        That is the distinction the scan needs.
        """
        scanned = sorted(self._live_source_files()) + sorted(self._live_doc_files())
        assert scanned, "the scan found no files at all"
        completed = subprocess.run(
            ["git", "check-ignore", "--stdin", "-z"],
            cwd=REPO_ROOT,
            input="\0".join(str(p.relative_to(REPO_ROOT)) for p in scanned) + "\0",
            capture_output=True,
            check=False,
            text=True,
        )
        ignored = {REPO_ROOT / name for name in completed.stdout.split("\0") if name}
        assert not (set(scanned) & ignored), (
            "the scan reached into ignored trees:\n"
            + "\n".join(
                str(p.relative_to(REPO_ROOT)) for p in sorted(set(scanned) & ignored)
            )
        )
