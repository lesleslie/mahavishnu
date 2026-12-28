"""Guard tests for the MCP launchd scripts in ``scripts/mcp-launchd/``.

These are the operational knobs that keep the MCP fleet's launchd setup
from regressing into the failure modes observed on 2026-12-27:

* OTLP export timeouts: the exporter's default 10s is shorter than
  Akosha's spans_substrate insert for a full 512-span batch (~14s), so
  large batches were dropped and filled the ``.err`` logs.
* Launch ordering: Akosha owns the :4318 OTLP receiver every exporter
  points at; the other wrappers wait for that port before starting so
  launchd starting all jobs at once does not produce a connection-refused
  burst.
* Log rotation: launchd holds the log descriptors open for the service's
  lifetime, so the supervisor truncates oversized logs in place.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT_DIR = REPO_ROOT / "scripts" / "mcp-launchd"
SCRIPTS = (
    SCRIPT_DIR / "mcp-ctl.sh",
    SCRIPT_DIR / "mcp-supervisor.sh",
    SCRIPT_DIR / "install.sh",
    REPO_ROOT / "scripts" / "launch_with_healthcheck.sh",
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_script_has_valid_bash_syntax(script: Path) -> None:
    if shutil.which("bash") is None:
        pytest.skip("bash is not available")
    assert script.is_file(), f"{script} is missing"
    completed = subprocess.run(
        ["bash", "-n", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def test_generator_raises_the_otlp_exporter_timeout_and_shrinks_the_batch() -> None:
    text = _read(SCRIPT_DIR / "mcp-ctl.sh")

    assert "OTEL_EXPORTER_OTLP_TIMEOUT=60" in text
    assert "OTEL_BSP_MAX_EXPORT_BATCH_SIZE=128" in text


def test_generator_waits_for_the_akosha_otlp_receiver_except_for_akosha() -> None:
    text = _read(SCRIPT_DIR / "mcp-ctl.sh")

    assert "MCP_LAUNCH_WAIT_PORT=4318" in text
    assert '[[ "$name" != "akosha" ]]' in text


def test_launch_wrapper_honours_the_wait_port() -> None:
    text = _read(REPO_ROOT / "scripts" / "launch_with_healthcheck.sh")

    assert "MCP_LAUNCH_WAIT_PORT" in text
    assert "MCP_LAUNCH_WAIT_TIMEOUT" in text


def test_supervisor_truncates_oversized_launchd_logs_in_place() -> None:
    text = _read(SCRIPT_DIR / "mcp-supervisor.sh")

    assert "LOG_MAX_BYTES=10485760" in text
    assert "rotate_logs()" in text
    assert ': > "$f"' in text
    assert "rotate_logs\n" in text


def test_install_copies_scripts_to_the_runtime_dir_before_symlinking() -> None:
    text = _read(SCRIPT_DIR / "install.sh")

    assert 'INSTALL_DIR="$HOME/.local/state/mcp/scripts/mcp-launchd"' in text
    assert (
        'cp "$SCRIPT_DIR/mcp-ctl.sh" "$SCRIPT_DIR/mcp-supervisor.sh" "$INSTALL_DIR/"'
        in text
    )
    assert 'ln -sf "$INSTALL_DIR/mcp-ctl.sh" "$BIN_DIR/mcp-ctl"' in text
    assert 'ln -sf "$INSTALL_DIR/mcp-supervisor.sh" "$BIN_DIR/mcp-supervisor"' in text
