"""Tests for scripts/measure-quality-signals.py — the correlation harness.

The harness measures the shipped scorer against the labelled corpus and
reports the correlation per dimension. The corpus it reads by default
has to be this repository's, resolved from the script's own location:
a path that moves with the working directory reads another checkout's
corpus when the command is run from elsewhere, and the figures it
prints are then about a different dataset.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "measure-quality-signals.py"
CORPUS_PATH = REPO_ROOT / "data" / "ml" / "content-quality-samples.jsonl"

pytestmark = pytest.mark.unit


def _load_harness() -> ModuleType:
    """Load the hyphenated script by path.

    The script's filename carries a hyphen, so it cannot be imported as
    a module by name — it is loaded from its path instead.
    """
    spec = importlib.util.spec_from_file_location(
        "measure_quality_signals", SCRIPT_PATH
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HARNESS = _load_harness()


class TestTheDefaultCorpus:
    """The corpus the harness measures against when it is given none."""

    def test_it_is_this_repositorys_corpus(self):
        """The corpus the repo ships with is the corpus it measures."""
        assert HARNESS.DEFAULT_CORPUS == CORPUS_PATH

    def test_it_is_resolved_from_the_script_not_the_working_directory(self):
        """A relative default reads whatever checkout the caller is in."""
        assert HARNESS.DEFAULT_CORPUS.is_absolute()
        assert HARNESS.REPO_ROOT == REPO_ROOT

    def test_it_exists(self):
        """A default that points at nothing measures nothing."""
        assert HARNESS.DEFAULT_CORPUS.exists()
