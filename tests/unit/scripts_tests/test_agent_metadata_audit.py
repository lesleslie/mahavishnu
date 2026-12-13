"""Tests for scripts/agent_metadata_audit.py — the agent-directory layout guard.

The guard exists because Claude Code scans agent directories *recursively*:
any ``.md`` file under an agents directory is loaded as an agent, including
files parked in a dot-prefixed subdirectory that looks like an archive.
Untracking those files in git hides them from version control but not from
the loader — 49 retired agents sat in ``.claude/agents/.archive/`` for four
months that way. See ``docs/decisions/agent-curation-strategy.md``.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.agent_metadata_audit import (
    check_dot_prefixed_subdirectories,
    default_agents_dirs,
    find_dot_prefixed_agent_files,
    load_agents,
    main,
)
from scripts.tool_frontmatter_validator import AgentFrontmatterValidator

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]


def _write_agent(path: Path, name: str = "demo") -> Path:
    """Write a minimal but valid agent definition."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"---\nname: {name}\ndescription: A demo agent used by the layout guard tests.\nmodel: inherit\n---\n\nBody text.\n",
        encoding="utf-8",
    )
    return path


def test_clean_agents_dir_has_no_findings(tmp_path: Path) -> None:
    """A directory with only top-level agents is clean."""
    _write_agent(tmp_path / "alpha.md", "alpha")
    _write_agent(tmp_path / "beta.md", "beta")

    assert find_dot_prefixed_agent_files(tmp_path) == []
    assert check_dot_prefixed_subdirectories(str(tmp_path)) == 0


def test_detects_agent_in_dot_prefixed_subdirectory(tmp_path: Path) -> None:
    """The regression this guard exists for: an archive inside the agents dir."""
    hidden = _write_agent(tmp_path / ".archive" / "retired.md", "retired")

    findings = find_dot_prefixed_agent_files(tmp_path)

    assert len(findings) == 1
    assert findings[0][0] == hidden
    assert findings[0][1] == ".archive"
    assert check_dot_prefixed_subdirectories(str(tmp_path)) == 1


def test_detects_nested_dot_prefixed_subdirectory(tmp_path: Path) -> None:
    """A dot-directory several levels down is still inside the scan path."""
    hidden = _write_agent(tmp_path / "sub" / ".deep" / "agent.md", "nested")

    findings = find_dot_prefixed_agent_files(tmp_path)

    assert len(findings) == 1
    assert findings[0][0] == hidden


def test_ignores_non_dot_subdirectory(tmp_path: Path) -> None:
    """A plain subdirectory is not a violation — only dot-prefixed ones are."""
    _write_agent(tmp_path / "subdir" / "agent.md", "nested")

    assert find_dot_prefixed_agent_files(tmp_path) == []


def test_ignores_dot_prefixed_filename_at_top_level(tmp_path: Path) -> None:
    """A dot-prefixed *file* is a different concern from a dot-prefixed dir."""
    _write_agent(tmp_path / ".hidden.md", "hidden")

    assert find_dot_prefixed_agent_files(tmp_path) == []


def test_missing_agents_dir_is_not_an_error(tmp_path: Path) -> None:
    """A missing agents directory yields no findings rather than raising."""
    missing = tmp_path / "does-not-exist"

    assert find_dot_prefixed_agent_files(missing) == []
    assert check_dot_prefixed_subdirectories(str(missing)) == 0


def test_main_exits_nonzero_on_violation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """main() returns 1 when an agent is hidden in a dot-prefixed subdirectory."""
    _write_agent(tmp_path / ".archive" / "retired.md", "retired")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "agent_metadata_audit.py",
            "--agents-dir",
            str(tmp_path),
            "--skip-user-agents-dir",
        ],
    )

    exit_code = main()
    out = capsys.readouterr().out

    assert exit_code == 1
    assert "DOT-PREFIXED SUBDIRECTORY SCAN" in out
    assert "FAILED:" in out


def test_main_exits_zero_when_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """main() returns 0 when the agents directory layout is clean."""
    _write_agent(tmp_path / "alpha.md", "alpha")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "agent_metadata_audit.py",
            "--agents-dir",
            str(tmp_path),
            "--skip-user-agents-dir",
        ],
    )

    exit_code = main()
    out = capsys.readouterr().out

    assert exit_code == 0
    assert "No agent files hidden in dot-prefixed subdirectories" in out


def test_the_default_scan_covers_the_whole_agent_estate(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The audit's default scan must load exactly the validator's estate.

    The frontmatter validator scans ``.claude/agents/`` and
    ``mahavishnu/mcp/agents/``; the audit scans the same estate, so a
    definition cannot be readable to one and invisible to the other.

    The loaded *set* is pinned, not the count alone: the audit prints a
    scan header for every directory it is given whether or not it loaded
    anything from it, so a scan that quietly dropped the second
    directory's files would still have printed both names.
    """
    dirs = default_agents_dirs()
    repo_root = dirs[0].parents[1]
    assert sorted(str(d.relative_to(repo_root)) for d in dirs) == [
        ".claude/agents",
        "mahavishnu/mcp/agents",
    ]

    validator_files = {
        path.resolve() for path in AgentFrontmatterValidator(dirs).agent_files()
    }
    audit_files = {Path(agent["path"]).resolve() for agent in load_agents(dirs)}
    assert audit_files == validator_files, (
        "the audit's default scan must load exactly the agent definitions "
        "the validator scans"
    )

    monkeypatch.setattr(
        sys, "argv", ["agent_metadata_audit.py", "--skip-user-agents-dir"]
    )

    exit_code = main()
    out = capsys.readouterr().out

    assert exit_code == 0
    assert f"Total agents found: {len(validator_files)}" in out, (
        "the audit's default scan must load every agent definition the validator scans"
    )


def test_a_block_scalar_fails_the_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The block-scalar rule the audit imports must fail the run."""
    (tmp_path / "folded.md").write_text(
        "---\nname: folded\ndescription: >-\n  A folded description.\n---\n\nBody.\n"
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "agent_metadata_audit.py",
            "--agents-dir",
            str(tmp_path),
            "--skip-user-agents-dir",
        ],
    )

    exit_code = main()
    out = capsys.readouterr().out

    assert exit_code == 1
    assert "block scalar" in out


def test_the_audit_imports_without_pyyaml(tmp_path: Path) -> None:
    """Importing the audit must not need PyYAML, and must not exit.

    The audit imports the validator for the block-scalar rule, and the
    validator used to exit at import time when PyYAML was missing — an
    exit path, and a hard dependency, the audit did not have and must
    not inherit. The import is checked in a subprocess so the blocker
    is in place before the module is loaded.

    The subprocess is given ``PYTHONPATH`` pointing at this checkout: a
    script's working directory does not put it on ``sys.path``, so
    without that the ``scripts`` package would resolve through the
    venv's editable install — a *different* tree — and the guard would
    pass against a copy that is not the one under test. The probe also
    asserts where the two modules resolved, so it fails loudly if it is
    ever pointed at another tree.
    """
    script = tmp_path / "import_audit.py"
    script.write_text(
        "import builtins\n"
        "import os\n"
        "\n"
        "_real_import = builtins.__import__\n"
        "\n"
        "\n"
        "def _blocked(name, *args, **kwargs):\n"
        "    if name == 'yaml' or name.startswith('yaml.'):\n"
        "        raise ImportError('PyYAML is blocked for this test')\n"
        "    return _real_import(name, *args, **kwargs)\n"
        "\n"
        "\n"
        "builtins.__import__ = _blocked\n"
        "\n"
        "import scripts.agent_metadata_audit as audit\n"
        "import scripts.tool_frontmatter_validator as validator\n"
        "\n"
        "_root = os.path.realpath(os.environ['REPO_ROOT'])\n"
        "for _module in (audit, validator):\n"
        "    _path = os.path.realpath(_module.__file__)\n"
        "    if not _path.startswith(_root + os.sep):\n"
        "        print(f'resolved elsewhere: {_module.__name__} -> {_path}')\n"
        "        raise SystemExit(3)\n"
        "\n"
        "print('imported')\n"
    )
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            [str(REPO_ROOT), *filter(None, [os.environ.get("PYTHONPATH")])]
        ),
        "REPO_ROOT": str(REPO_ROOT),
    }

    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "imported" in result.stdout
