"""Tests for cross-repo discovery and the repository name resolver."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mahavishnu.plan_execution_index.repos import (
    canonical_repo_name,
    discover_repo_roots,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_discovers_repos_with_existing_paths(tmp_path: Path) -> None:
    present = tmp_path / "akosha"
    present.mkdir()
    manifest = tmp_path / "ecosystem.yaml"
    manifest.write_text(
        "version: '1.0'\n"
        "repos:\n"
        "- name: akosha\n"
        f"  path: {present}\n"
        "- name: absent\n"
        f"  path: {tmp_path / 'nope'}\n",
        encoding="utf-8",
    )
    roots = discover_repo_roots(manifest)
    assert [r.name for r in roots] == ["akosha"]
    assert roots[0].path == present


def test_only_selects_named_repos(tmp_path: Path) -> None:
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    manifest = tmp_path / "ecosystem.yaml"
    manifest.write_text(
        "repos:\n"
        f"- name: a\n  path: {tmp_path / 'a'}\n"
        f"- name: b\n  path: {tmp_path / 'b'}\n",
        encoding="utf-8",
    )
    roots = discover_repo_roots(manifest, only=["b"])
    assert [r.name for r in roots] == ["b"]


def test_missing_manifest_is_empty_not_an_error(tmp_path: Path) -> None:
    assert discover_repo_roots(tmp_path / "nope.yaml") == []


def test_malformed_manifest_is_empty_not_an_error(tmp_path: Path) -> None:
    manifest = tmp_path / "ecosystem.yaml"
    manifest.write_text("repos: [not, a, mapping]\n", encoding="utf-8")
    assert discover_repo_roots(manifest) == []


class TestTheRepositoryName:
    """The name is the repository's, not the checkout directory's.

    The bundle ids, the blocker resolution and the rendered reasons are
    all keyed by repository name, and the name is written into the
    document. So a name taken from the *directory* would make the
    tracked index depend on where it was generated: a worktree, or a
    clone under any other name, would render a different document, and
    ``--check`` would report staleness that no corpus change caused.

    ``pyproject.toml`` carries the name in tracked metadata. The
    directory name is the fallback for a checkout with no
    ``pyproject.toml``.
    """

    def test_the_repository_name_is_the_package_name(self, tmp_path: Path) -> None:
        """The name comes from ``pyproject.toml``, not from the directory."""
        checkout = tmp_path / "some-other-name"
        checkout.mkdir()
        (checkout / "pyproject.toml").write_text(
            '[project]\nname = "mahavishnu"\n', encoding="utf-8"
        )
        assert canonical_repo_name(checkout) == "mahavishnu"

    def test_a_checkout_without_a_pyproject_falls_back_to_its_directory(
        self, tmp_path: Path
    ) -> None:
        checkout = tmp_path / "some-other-name"
        checkout.mkdir()
        assert canonical_repo_name(checkout) == "some-other-name"

    def test_a_malformed_pyproject_falls_back_to_its_directory(
        self, tmp_path: Path
    ) -> None:
        checkout = tmp_path / "some-other-name"
        checkout.mkdir()
        (checkout / "pyproject.toml").write_text(
            "not = [valid toml\n", encoding="utf-8"
        )
        assert canonical_repo_name(checkout) == "some-other-name"
