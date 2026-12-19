"""Tests for the agent estate's readability without a YAML library.

The Pax harness reads agent definitions through a frontmatter reader that
has no YAML dependency: ``_parse_frontmatter`` in
``pydantic_ai_harness/sub_agents/_disk.py`` partitions each line on its
first colon and keeps the remainder as the value. A folded
``description: >-`` block reached that reader as the two characters
``>-``, with the block dropped — and the description is the field an
agent is routed by.

Four things are guarded here:

1. the estate's agent definitions are readable by such a reader — every
   value on one line, and the reader and a YAML parser agree on it;
2. the form cannot come back — a folded description is a critical issue;
3. the mirror reader in ``scripts/tool_frontmatter_validator.py`` still
   behaves like the reader it copies;
4. the estate is scanned in the places the one list says it is — the
   validator's ``AGENT_DIRS`` is the only copy of the list, the audit
   imports it, and both default scans read it.

The third guard needs care. The mirror is a hand-copy of the harness's
reader, and the cross-check against the harness itself uses
``pytest.importorskip``, so it does not run in an environment where the
harness is absent — the mirror would then be unguarded. So the expected
outputs live in a committed fixture,
``tests/fixtures/agent_frontmatter/reader_cases.json``, and an
always-running test pins the mirror to it.

That fixture was derived by reading ``_parse_frontmatter`` in the source
of harness 0.80.0 — it was **not** captured from a run of the harness. The
cited line ranges were re-verified against harness 0.81.0 on 2026-12-13,
whose reader is unchanged at every cited range. The fixture therefore
states what the source's rules prescribe for each shape of frontmatter; it
does not prove that the installed harness behaves that way. What proves
that is the cross-check, which runs only where ``pydantic_ai_harness`` can
be imported.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Any

import pytest
import yaml

# The validator's module is imported through the ``scripts`` package so
# that it resolves the same way for pytest and for the type checker.
from scripts import tool_frontmatter_validator
from scripts.agent_metadata_audit import main as audit_main
from scripts.tool_frontmatter_validator import (
    AGENT_DIRS,
    AgentFrontmatterValidator,
    check_agent_frontmatter,
    find_block_scalar_values,
    main,
    read_frontmatter_without_yaml,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
READER_CASES_PATH = (
    REPO_ROOT / "tests" / "fixtures" / "agent_frontmatter" / "reader_cases.json"
)

#: The shapes of frontmatter the reader has to handle. The fixture must
#: hold a case for each of them, so a shape cannot quietly go missing.
REQUIRED_SHAPES = (
    "folded_block_scalar",
    "literal_block_scalar",
    "single_line_scalar",
    "quoted_scalar",
    "block_list",
    "key_with_empty_value",
    "line_with_no_colon",
    "value_with_colon",
)

#: The number of agent definitions in the estate: 58 in ``.agents/agents/``,
#: 70 in ``.pax/home-assets/agents/``, 58 in ``.claude/agents/`` and 3 in
#: ``mahavishnu/mcp/agents/``.
AGENT_COUNT = 189

pytestmark = pytest.mark.unit


def _agent_files() -> list[Path]:
    """Every agent definition in the estate.

    The traversal is the validator's own: both agent directories,
    recursively.
    """
    files: list[Path] = []
    for directory in AGENT_DIRS:
        files.extend(sorted(directory.rglob("*.md")))
    return files


def _reader_cases() -> list[dict[str, Any]]:
    """The derived reader fixture, loaded from disk."""
    payload = json.loads(READER_CASES_PATH.read_text(encoding="utf-8"))
    return payload["cases"]


def _frontmatter_text(path: Path) -> str:
    """Return the raw frontmatter text of an agent definition."""
    text = path.read_text()
    assert text.startswith("---\n"), f"{path} has no frontmatter block"
    end = text.find("\n---\n", 3)
    assert end > 0, f"{path} has no closing frontmatter delimiter"
    return text[4:end]


def test_the_agent_estate_is_readable_without_a_yaml_library() -> None:
    """Every agent definition must survive a reader with no YAML library."""
    validator = AgentFrontmatterValidator(AGENT_DIRS)

    results = validator.validate_all_agents()

    failures = [
        (result.file_path.name, [issue.message for issue in result.issues])
        for result in results
        if not result.valid
    ]
    assert failures == [], (
        f"agent definitions a reader without a YAML library cannot read: {failures}"
    )
    assert len(results) == AGENT_COUNT, (
        f"the estate holds {AGENT_COUNT} agent definitions "
        "(58 in .agents/agents, 70 in .pax/home-assets/agents, "
        "58 in .claude/agents, 3 in mahavishnu/mcp/agents); "
        f"found {len(results)}. Update AGENT_COUNT when the estate changes."
    )


def test_both_default_scans_read_the_one_agent_directory_list(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Both scripts' default scans must read the validator's one list.

    The estate is written down once, in the validator's ``AGENT_DIRS``,
    and the audit imports it. If either default scan stops reading that
    list — by hard-coding its own directories, say — the two can drift
    apart again and a definition can be checked by one and invisible to
    the other.

    The list is pointed at a temporary directory holding one known agent
    file, so each default scan has to report that file and only it.
    """
    agent = tmp_path / "the-only-agent.md"
    agent.write_text(
        "---\n"
        "name: the-only-agent\n"
        "description: >-\n"
        "  A folded description, which a reader without a YAML library\n"
        "  cannot read.\n"
        "model: inherit\n"
        "---\n"
        "\n"
        "Body.\n"
    )
    monkeypatch.setattr(tool_frontmatter_validator, "AGENT_DIRS", (tmp_path,))

    monkeypatch.setattr(sys, "argv", ["tool_frontmatter_validator.py"])
    validator_exit = main()
    validator_out = capsys.readouterr().out

    monkeypatch.setattr(
        sys, "argv", ["agent_metadata_audit.py", "--skip-user-agents-dir"]
    )
    audit_exit = audit_main()
    audit_out = capsys.readouterr().out

    assert validator_exit == 1, "the folded description must fail the scan"
    assert "Agent files checked: 1" in validator_out
    assert str(agent) in validator_out, (
        "the validator's default scan must report the file in the list"
    )

    assert audit_exit == 1, "the folded description must fail the scan"
    assert "Total agents found: 1" in audit_out
    assert "the-only-agent.md" in audit_out, (
        "the audit's default scan must report the file in the list"
    )


def test_no_agent_description_uses_a_block_scalar() -> None:
    """The folded form is what the harness cannot read; it must not return."""
    offenders = []
    for path in _agent_files():
        findings = find_block_scalar_values(_frontmatter_text(path))
        if findings:
            offenders.append((path.name, findings))

    assert offenders == [], f"agent definitions using a block scalar: {offenders}"


def test_the_reader_and_a_yaml_parser_agree_on_every_agent() -> None:
    """The reader this repository checks with must read what YAML reads."""
    for path in _agent_files():
        frontmatter = _frontmatter_text(path)
        parsed = yaml.safe_load(frontmatter)
        reader = read_frontmatter_without_yaml(frontmatter.splitlines())

        for key in ("name", "description"):
            assert reader.get(key) == parsed.get(key), (
                f"{path.name}: a reader without a YAML library reads a "
                f"different '{key}' than a YAML parser does"
            )


def test_the_fixture_covers_every_frontmatter_shape() -> None:
    """The fixture must hold a case for each shape the reader must handle."""
    shapes = {case["shape"] for case in _reader_cases()}

    missing = set(REQUIRED_SHAPES) - shapes
    assert not missing, f"the reader fixture does not cover: {sorted(missing)}"


def test_the_mirror_reader_produces_the_outputs_the_source_prescribes() -> None:
    """The mirror must produce exactly what the reader's source prescribes.

    The expected outputs come from the committed fixture, which was
    derived by reading ``_parse_frontmatter`` in the source of harness
    0.80.0 rather than captured from a run of it; its cited line ranges
    were re-verified against harness 0.81.0 on 2026-12-13, whose reader is
    unchanged at every cited range. So this test proves the mirror agrees
    with the source's rules; the cross-check below is what proves the
    installed harness agrees with them.
    """
    for case in _reader_cases():
        assert read_frontmatter_without_yaml(case["lines"]) == case["expected"], (
            f"{case['name']}: the mirror reader does not produce the output "
            f"the source prescribes — {case['rule']}"
        )


def test_a_folded_description_is_a_critical_issue(tmp_path: Path) -> None:
    """The form the harness cannot read must fail the validator."""
    agent = tmp_path / "folded.md"
    agent.write_text(
        "---\n"
        "name: folded\n"
        "description: >-\n"
        "  A description written as a folded block, which a reader without\n"
        "  a YAML library cannot read.\n"
        "model: sonnet\n"
        "---\n"
        "\n"
        "Body.\n"
    )

    result = AgentFrontmatterValidator((tmp_path,)).validate_agent_file(agent)

    assert result.valid is False
    assert any(issue.field == "description" for issue in result.issues)


def test_an_unrestricted_agent_is_reported_not_failed(tmp_path: Path) -> None:
    """An agent with no tool restriction is counted, not failed."""
    agent = tmp_path / "unrestricted.md"
    agent.write_text(
        "---\n"
        "name: free\n"
        "description: An agent that declares no tool restriction.\n"
        "model: sonnet\n"
        "---\n"
        "\n"
        "Body.\n"
    )
    validator = AgentFrontmatterValidator((tmp_path,))

    result = validator.validate_agent_file(agent)

    assert result.valid is True, "an unrestricted agent is not an error"
    assert validator.unrestricted_agents([result]) == [agent]


def test_a_missing_path_is_reported_instead_of_raising(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A path that does not exist must not die with a FileNotFoundError."""
    missing = tmp_path / "does-not-exist.md"
    monkeypatch.setattr(sys, "argv", ["tool_frontmatter_validator.py", str(missing)])

    exit_code = main()

    out = capsys.readouterr().out
    assert exit_code == 1
    assert "neither a known command nor an existing path" in out
    assert "Traceback" not in out


def test_an_unknown_command_is_reported_instead_of_raising(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A mistyped command must print the usage, not a traceback."""
    monkeypatch.setattr(
        sys, "argv", ["tool_frontmatter_validator.py", "validate-everything"]
    )

    exit_code = main()

    out = capsys.readouterr().out
    assert exit_code == 1
    assert "validate-all" in out
    assert "Traceback" not in out


def test_a_directory_target_skips_files_that_are_not_agent_definitions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A README in a pointed-at directory must not fail the run."""
    (tmp_path / "agent.md").write_text(
        "---\nname: an-agent\ndescription: An agent definition.\n---\n\nBody.\n"
    )
    (tmp_path / "README.md").write_text("# A readme\n\nNot an agent.\n")

    exit_code = check_agent_frontmatter((), tmp_path)

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "Agent files checked: 1" in out
    assert "Skipped (not an agent definition): 1" in out


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root bypasses file permissions",
)
def test_an_unreadable_file_in_a_directory_target_is_an_issue(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file the validator cannot read must fail the run, not be skipped.

    Skipping it would turn a permission error into a silent pass, which
    is the shape of defect this guard exists to catch.
    """
    locked = tmp_path / "locked.md"
    locked.write_text(
        "---\nname: locked\ndescription: An agent definition.\n---\n\nBody.\n"
    )
    locked.chmod(0o000)
    try:
        exit_code = check_agent_frontmatter((), tmp_path)
    finally:
        locked.chmod(0o644)

    out = capsys.readouterr().out
    assert exit_code == 1
    assert "File cannot be read" in out


def test_the_installed_harness_reader_returns_the_real_description() -> None:
    """The harness's own reader must read a converted agent's description.

    This is the reader that will load the estate in production, not a
    mirror of it.
    """
    disk = pytest.importorskip(
        "pydantic_ai_harness.sub_agents._disk",
        reason="pydantic_ai_harness is not installed in this environment",
    )

    for path in _agent_files():
        frontmatter = _frontmatter_text(path)
        fields = disk._parse_frontmatter(frontmatter.splitlines())
        parsed = yaml.safe_load(frontmatter)

        assert fields.get("description") == parsed["description"], (
            f"{path.name}: the harness reader does not return the file's description"
        )


def test_the_harness_reader_produces_the_outputs_the_fixture_prescribes() -> None:
    """The fixture must hold what the harness's own reader produces.

    This is the check that makes the fixture's derivation falsifiable:
    where the harness can be imported, the expected outputs are compared
    against it and not only against the source's rules.
    """
    disk = pytest.importorskip(
        "pydantic_ai_harness.sub_agents._disk",
        reason="pydantic_ai_harness is not installed in this environment",
    )

    for case in _reader_cases():
        assert disk._parse_frontmatter(case["lines"]) == case["expected"], (
            f"{case['name']}: the harness reader does not produce the output "
            f"the fixture prescribes — {case['rule']}"
        )


def test_the_mirror_reader_agrees_with_the_harness_reader() -> None:
    """The reader this repository checks with must not drift from the harness."""
    disk = pytest.importorskip(
        "pydantic_ai_harness.sub_agents._disk",
        reason="pydantic_ai_harness is not installed in this environment",
    )

    samples = [
        ["name: a", "description: plain text"],
        ["name: b", "description: 'quoted text'"],
        ["name: c", "description: 'has: colon'"],
        ["tools:", "  - Read", "  - Grep"],
        ["description: >-", "  folded"],
    ]

    for sample in samples:
        assert read_frontmatter_without_yaml(sample) == disk._parse_frontmatter(
            sample
        ), f"the mirror and the harness disagree on {sample!r}"
