"""Tests for cross-repo discovery."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mahavishnu.plan_execution_index.repos import discover_repo_roots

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
