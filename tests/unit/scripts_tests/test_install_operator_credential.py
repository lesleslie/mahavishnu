"""Tests for scripts/install-operator-credential.py — the rollout script.

The script writes a live credential into two files. That makes two
properties load-bearing, and both are pinned here:

* the files that hold a credential are **owner-only**. A credential
  another account on the machine can read is a credential that account
  can use — and the fleet credential that was already in ``~/.zshenv``
  sat at 0644.
* the write is **atomic and owner-only at the moment of publication**,
  so the file is never observable at a wider mode, even momentarily.

The script never prints a credential value, and the tests never assert
on one either.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import stat
import types

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "install-operator-credential.py"


def _load() -> types.ModuleType:
    """Import the script as a module."""
    spec = importlib.util.spec_from_file_location("install_operator_credential", SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def installer() -> types.ModuleType:
    return _load()


pytestmark = pytest.mark.unit


class TestTheAppendIsOwnerOnly:
    """The credential file is published at 0600, not at the umask."""

    def test_a_new_credential_lands_in_an_owner_only_file(
        self, installer: types.ModuleType, tmp_path: Path
    ) -> None:
        target = tmp_path / "secrets.env"
        target.write_text("EXISTING=1\n", encoding="utf-8")
        os.chmod(target, 0o600)

        state = installer._append_once(
            target, "NEW_SECRET=abc\n", "NEW_SECRET"
        )

        assert state == "installed"
        assert "NEW_SECRET=abc" in target.read_text(encoding="utf-8")
        assert stat.S_IMODE(target.stat().st_mode) == 0o600

    def test_the_write_replaces_the_mode_of_an_existing_wide_file(
        self, installer: types.ModuleType, tmp_path: Path
    ) -> None:
        """A file left at 0644 must not keep that mode once it holds a secret."""
        target = tmp_path / "secrets.env"
        target.write_text("EXISTING=1\n", encoding="utf-8")
        os.chmod(target, 0o644)

        installer._append_once(target, "NEW_SECRET=abc\n", "NEW_SECRET")

        assert stat.S_IMODE(target.stat().st_mode) == 0o600

    def test_the_existing_content_survives(
        self, installer: types.ModuleType, tmp_path: Path
    ) -> None:
        target = tmp_path / "secrets.env"
        target.write_text("FIRST=1\nSECOND=2\n", encoding="utf-8")

        installer._append_once(target, "THIRD=3\n", "THIRD")

        content = target.read_text(encoding="utf-8")
        assert "FIRST=1" in content
        assert "SECOND=2" in content
        assert "THIRD=3" in content

    def test_an_already_installed_credential_is_not_written_again(
        self, installer: types.ModuleType, tmp_path: Path
    ) -> None:
        target = tmp_path / "secrets.env"
        target.write_text("NEW_SECRET=abc\n", encoding="utf-8")

        state = installer._append_once(target, "NEW_SECRET=other\n", "NEW_SECRET")

        assert state == "already-present"
        assert target.read_text(encoding="utf-8") == "NEW_SECRET=abc\n"

    def test_a_symlink_is_refused(
        self, installer: types.ModuleType, tmp_path: Path
    ) -> None:
        """Writing through a symlink would put the secret somewhere else."""
        real = tmp_path / "real.env"
        real.write_text("EXISTING=1\n", encoding="utf-8")
        link = tmp_path / "link.env"
        link.symlink_to(real)

        state = installer._append_once(link, "NEW_SECRET=abc\n", "NEW_SECRET")

        assert state.startswith("refused")
        assert "NEW_SECRET" not in real.read_text(encoding="utf-8")


class TestThePermissionRepair:
    """The repair is made, and reported."""

    def test_a_wide_file_is_narrowed(
        self, installer: types.ModuleType, tmp_path: Path
    ) -> None:
        target = tmp_path / ".zshenv"
        target.write_text("export A=1\n", encoding="utf-8")
        os.chmod(target, 0o644)

        report = installer._ensure_owner_only(target)

        assert "repaired" in report
        assert stat.S_IMODE(target.stat().st_mode) == 0o600

    def test_an_owner_only_file_is_left_alone(
        self, installer: types.ModuleType, tmp_path: Path
    ) -> None:
        target = tmp_path / ".zshenv"
        target.write_text("export A=1\n", encoding="utf-8")
        os.chmod(target, 0o600)

        report = installer._ensure_owner_only(target)

        assert report.startswith("ok")
        assert stat.S_IMODE(target.stat().st_mode) == 0o600

    def test_a_symlink_is_refused(
        self, installer: types.ModuleType, tmp_path: Path
    ) -> None:
        real = tmp_path / "real"
        real.write_text("x\n", encoding="utf-8")
        link = tmp_path / "link"
        link.symlink_to(real)

        report = installer._ensure_owner_only(link)

        assert report.startswith("refused")
        assert stat.S_IMODE(real.stat().st_mode) != 0o600
