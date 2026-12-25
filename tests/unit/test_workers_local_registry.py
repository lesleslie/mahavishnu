"""The per-machine worker overlay carries workers the tracked registry cannot.

The tracked registry in ``mahavishnu/workers/registry.py`` ships in the
``mahavishnu`` source distribution. A worker for a private project would
publish that project's name to every install, so such a worker is
declared in ``settings/workers.local.yaml`` -- a gitignored file on the
operator's machine -- and merged into the registry when the module loads.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

from mahavishnu.workers.registry import LOCAL_WORKERS_PATH, _load_local_workers

REPO_ROOT = Path(__file__).resolve().parents[2]

OVERLAY = """
workers:
  - worker_type: application-example
    name: Example
    command: ""
    category: application
    description: An example application worker
    mcp_server: example-mcp
    supports_interactive: false
    auth_kind: mcp_credential
    runtime_kind: none
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "workers.local.yaml"
    path.write_text(text)
    return path


class TestLocalWorkersOverlay:
    def test_a_missing_overlay_is_not_an_error(self, tmp_path: Path) -> None:
        """A machine with no private workers simply has no overlay."""
        assert _load_local_workers(tmp_path / "absent.yaml") == {}

    def test_an_overlay_entry_becomes_a_worker_config(self, tmp_path: Path) -> None:
        loaded = _load_local_workers(_write(tmp_path, OVERLAY))
        assert set(loaded) == {"application-example"}
        config = loaded["application-example"]
        assert config.name == "Example"
        assert config.description == "An example application worker"
        assert config.category.value == "application"
        assert config.mcp_server == "example-mcp"
        assert config.auth_kind.value == "mcp_credential"
        assert config.runtime_kind.value == "none"
        assert config.supports_interactive is False

    def test_an_unknown_field_is_rejected(self, tmp_path: Path) -> None:
        """A malformed overlay fails loudly rather than dropping a worker."""
        with pytest.raises(ValueError, match="unknown worker field"):
            _load_local_workers(
                _write(tmp_path, "workers:\n  - worker_type: x\n    nonsense: 1\n")
            )

    def test_the_overlay_file_is_gitignored(self) -> None:
        """The overlay must never be committable.

        The whole point of the file is that it stays on one machine. A
        tracked overlay would publish the private worker it carries.
        """
        completed = subprocess.run(
            [
                "git",
                "check-ignore",
                "-q",
                str(LOCAL_WORKERS_PATH.relative_to(REPO_ROOT)),
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
        )
        assert completed.returncode == 0, (
            f"{LOCAL_WORKERS_PATH} is not gitignored -- it would be published"
        )

    @pytest.mark.req(["REQ-PRIVSCRUB-005"])
    def test_an_overlay_worker_reaches_the_registry(self, tmp_path: Path) -> None:
        """A worker declared in the overlay reaches the registry the CLI reads."""
        overlay = _write(tmp_path, OVERLAY)
        completed = subprocess.run(
            [
                sys.executable,
                "-c",
                "from mahavishnu.workers.registry import WORKER_REGISTRY; "
                "print('application-example' in WORKER_REGISTRY)",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            check=True,
            text=True,
            env={**os.environ, "MAHAVISHNU_LOCAL_WORKERS": str(overlay)},
        )
        assert completed.stdout.strip() == "True", completed.stderr
