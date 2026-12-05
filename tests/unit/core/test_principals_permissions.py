"""The principals directory is a boundary, and it is warned about.

The principals file holds the list of principals the identity channel
accepts, and it is written at 0600. The **directory** is the other
half of that protection: a directory another local account can write is
a directory that account can replace the file in, whatever mode the
file itself carries.

The write path creates the directory at 0700 -- but it creates it only
when it is missing. A directory that already existed keeps the mode it
was created with, so the boundary is not enforced; it is *reported*.
That is what these tests pin: the record's claim and the code's
behaviour must not drift apart again.
"""

from __future__ import annotations

import logging
import stat
from typing import TYPE_CHECKING

from mahavishnu.core.principals import (
    _prepare_parent,
    _warn_if_permissive,
)

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _mode_of(path: Path) -> int:
    """The permission bits of a path."""
    return stat.S_IMODE(path.stat().st_mode)


class TestTheDirectoryIsWarnedAbout:
    def test_a_permissive_directory_is_reported(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        directory = tmp_path / "principals"
        directory.mkdir()
        directory.chmod(0o755)
        target = directory / "principals.yaml"
        target.write_text("users: []\n", encoding="utf-8")
        target.chmod(0o600)

        with caplog.at_level(logging.WARNING, logger="mahavishnu.core.principals"):
            _warn_if_permissive(target)

        messages = [record.getMessage() for record in caplog.records]
        assert any("principals directory is accessible" in m for m in messages), messages

    def test_a_private_directory_is_not_reported(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        directory = tmp_path / "principals"
        directory.mkdir()
        directory.chmod(0o700)
        target = directory / "principals.yaml"
        target.write_text("users: []\n", encoding="utf-8")
        target.chmod(0o600)

        with caplog.at_level(logging.WARNING, logger="mahavishnu.core.principals"):
            _warn_if_permissive(target)

        messages = [record.getMessage() for record in caplog.records]
        assert not any("principals directory" in m for m in messages), messages


class TestTheDirectoryIsCreatedPrivate:
    def test_a_missing_directory_is_created_at_0700(self, tmp_path: Path) -> None:
        """The mode the write path creates it with is the mode that protects it."""
        target = tmp_path / "nested" / "principals.yaml"

        _prepare_parent(target)

        assert _mode_of(target.parent) == 0o700

    def test_an_existing_directory_keeps_its_mode(self, tmp_path: Path) -> None:
        """The write path creates the directory; it does not police one it finds."""
        directory = tmp_path / "principals"
        directory.mkdir()
        directory.chmod(0o755)
        target = directory / "principals.yaml"

        _prepare_parent(target)

        assert _mode_of(directory) == 0o755
