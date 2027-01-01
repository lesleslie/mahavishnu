"""The process log level must survive third-party import side effects.

``crackerjack/__init__.py`` used to call, at import time::

    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING),
        cache_logger_on_first_use=True,
    )

Its own comment said it silenced structlog "so oneiric's later
``configure_logging(DEBUG)`` call takes effect normally" -- but
``oneiric.core.logging.configure_logging`` is only ever called from an
entry point, never from a library import. A library consumer
(mahavishnu's MCP server) never ran such an entry point, so structlog
stayed pinned at WARNING for the life of the process and every
INFO/DEBUG line was dropped.

That is how a change-point tick loop that had *never once run* stayed
invisible: the lifecycle could not log "started", and the detector
could not log "drift detected".

The import-time block was removed by Tasks 4 and 5 of
``docs/plans/2026-12-30-bodai-logging-standardization.md`` (the quieting
moved into crackerjack's CLI entry point), and the guard against its
return lives in crackerjack's ``tests/test_import_logging.py``. The
tests below still simulate the downgrade: the defensive re-assert in
``configure_logging`` exists for the next third-party import that does
the same thing.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import subprocess
import sys
from typing import Any

import structlog

from mahavishnu.core.bootstrap import configure_logging
from mahavishnu.core.config import MahavishnuSettings


def _simulate_crackerjack_downgrade() -> None:
    """Reproduce crackerjack's import-time structlog.configure."""
    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING),
        cache_logger_on_first_use=True,
    )


def test_configure_logging_restores_the_structlog_level() -> None:
    """After the downgrade, the level must come back."""
    previous_wrapper = structlog.get_config()["wrapper_class"]
    previous_handlers = list(logging.getLogger().handlers)
    previous_level = logging.getLogger().level
    try:
        _simulate_crackerjack_downgrade()
        assert (
            structlog.get_config()["wrapper_class"].__name__
            == "BoundLoggerFilteringAtWarning"
        )

        configure_logging(MahavishnuSettings())

        assert (
            structlog.get_config()["wrapper_class"].__name__
            == "BoundLoggerFilteringAtInfo"
        )
    finally:
        structlog.configure(wrapper_class=previous_wrapper)
        logging.getLogger().handlers = previous_handlers
        logging.getLogger().setLevel(previous_level)


def test_configure_logging_installs_a_stdlib_root_handler() -> None:
    """224 modules use stdlib logging; without a root handler they are mute."""
    previous_handlers = list(logging.getLogger().handlers)
    previous_level = logging.getLogger().level
    try:
        logging.getLogger().handlers = []
        logging.getLogger().setLevel(logging.WARNING)

        configure_logging(MahavishnuSettings())

        root = logging.getLogger()
        assert root.handlers, "no root handler: every stdlib INFO line is dropped"
        assert root.level <= logging.INFO
    finally:
        logging.getLogger().handlers = previous_handlers
        logging.getLogger().setLevel(previous_level)


def test_configure_logging_never_raises() -> None:
    """Logging setup must never block startup."""
    configure_logging(None)
    configure_logging(MahavishnuSettings())


def test_the_app_restores_logging_after_its_imports() -> None:
    """The app must not leave the process muted after a crackerjack import."""
    import mahavishnu.core.app as app_module

    previous_wrapper = structlog.get_config()["wrapper_class"]
    try:
        _simulate_crackerjack_downgrade()

        app = app_module.MahavishnuApp()

        assert (
            structlog.get_config()["wrapper_class"].__name__
            == "BoundLoggerFilteringAtInfo"
        )
        assert app.config is not None
    finally:
        structlog.configure(wrapper_class=previous_wrapper)


_PROBE_MARKER = "MAHAVISHNU_IMPORT_PROBE "

# Runs in a *fresh* interpreter: this process has already imported the
# module and configured logging, so only a subprocess can measure what the
# import alone does. The snapshot is taken before and after the import in
# the same interpreter, so "unchanged" is measured against structlog's own
# untouched default rather than a hard-coded class name.
_IMPORT_PROBE = """
import json
import logging
import structlog


def snapshot():
    config = structlog.get_config()
    return {
        "root_handlers": len(logging.getLogger().handlers),
        "root_level": logging.getLogger().level,
        "wrapper_class": getattr(config["wrapper_class"], "__name__", ""),
        "wrapper_class_repr": repr(config["wrapper_class"]),
        "cache_logger_on_first_use": config["cache_logger_on_first_use"],
        "logger_factory": repr(config["logger_factory"]),
        "processors": [repr(processor) for processor in config["processors"]],
        "structlog_configured": structlog.is_configured(),
    }


before = snapshot()

import mahavishnu.core.bootstrap

after = snapshot()
print(
    "MAHAVISHNU_IMPORT_PROBE "
    + json.dumps(
        {
            "before": before,
            "after": after,
            "module_file": mahavishnu.core.bootstrap.__file__,
        }
    )
)
"""


def _parse_probe(stdout: str) -> dict[str, Any]:
    """Return the probe payload from the subprocess's stdout."""
    for line in reversed(stdout.splitlines()):
        if line.startswith(_PROBE_MARKER):
            return json.loads(line[len(_PROBE_MARKER) :])
    raise AssertionError(f"probe printed no {_PROBE_MARKER!r} line:\n{stdout}")


def test_importing_bootstrap_configures_no_logging() -> None:
    """``import mahavishnu.core.bootstrap`` must not touch logging state.

    ``configure_logging`` is an entry-point call (``mahavishnu/core/app.py``,
    ``mahavishnu/mcp/lifecycle.py``); the import itself must stay silent, per
    the contract in ``docs/decisions/2026-12-30-bodai-logging-contract.md``.
    """
    repo_root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [sys.executable, "-c", _IMPORT_PROBE],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, (
        f"probe failed (exit {result.returncode}):\n{result.stdout}\n{result.stderr}"
    )
    probe = _parse_probe(result.stdout)
    before = probe["before"]
    after = probe["after"]

    # The baseline is a pristine interpreter: structlog has never been
    # configured and the stdlib root logger has no handler.
    assert before["structlog_configured"] is False
    assert before["root_handlers"] == 0

    assert after["root_handlers"] == before["root_handlers"], (
        "the import added a root handler"
    )
    assert after["wrapper_class"] == before["wrapper_class"], (
        "the import changed structlog's wrapper class"
    )
    assert after == before, "the import changed the process logging state"

    module_file = Path(probe["module_file"]).resolve()
    assert module_file.is_relative_to(repo_root), (
        f"probe imported {module_file}, not this checkout's mahavishnu"
    )
