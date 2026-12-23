"""Tests for mahavishnu.core.gate_format_drift — the read-only gate pre-flight."""

from __future__ import annotations

import json
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from mahavishnu.core import gate_format_drift
from mahavishnu.core.gate_format_drift import (
    REWRITING_HOOKS,
    DriftFinding,
    DriftScanResult,
    _classify_change,
    _HookSpec,
    drift_result_to_dict,
    format_drift_report,
    main,
    scan_gate_formatter_drift,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path


def _git(repo: Path, *args: str) -> None:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def _init_repo(repo: Path, files: Mapping[str, str]) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    for relative, content in files.items():
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "add", "-f", "-A")


def _python_hook(code: str) -> tuple[str, ...]:
    return (sys.executable, "-c", code)


# --- change classification -------------------------------------------------


@pytest.mark.parametrize(
    ("path", "before", "after", "expected"),
    [
        ("a.txt", b"one\n", b"one  \n", "formatting"),
        ("a.py", b"x = 1\n", b"x = 1  \n", "formatting"),
        ("a.py", b"x=1\n", b"x = 1\n", "formatting"),
        ("a.py", b"x = 1\n", b"x = 2\n", "content"),
        ("a.json", b'{"b": 1, "a": 2}\n', b'{\n "a": 2,\n "b": 1\n}\n', "formatting"),
        ("a.json", b'{"a": 2}\n', b'{"a": 3}\n', "content"),
        ("a.md", b"# Title\n\n* one\n", b"# Title\n\n- one\n", "formatting"),
        ("a.md", b"# Title\n\nhello\n", b"# Title\n\ngoodbye\n", "content"),
        ("a.txt", b"\x74eh\n", b"the\n", "content"),
    ],
)
def test_classify_change(path: str, before: bytes, after: bytes, expected: str) -> None:
    assert _classify_change(path, before, after) == expected


def test_markdown_rendering_failure_counts_as_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A renderer that cannot answer must not claim the file is formatting.

    The markdown check is a convenience, not the contract: an
    un-decodable document or a renderer that rejects the input is a
    content change, so the scan still reports the file.
    """
    from crackerjack.tools import mdformat_wrapper

    assert _classify_change("a.md", b"\xff\xfe", b"\xfe") == "content"

    def explode(_before: str, _after: str) -> bool:
        raise TypeError("renderer rejected the document")

    monkeypatch.setattr(mdformat_wrapper, "_rendering_changes", explode)
    assert _classify_change("a.md", b"# A\n", b"# B\n") == "content"


def test_markdown_rendering_missing_crackerjack_counts_as_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "crackerjack.tools.mdformat_wrapper", None)
    assert _classify_change("a.md", b"# A\n", b"# B\n") == "content"


# --- report / JSON / CLI entry point --------------------------------------


def test_format_drift_report_lists_findings_and_problems() -> None:
    result = DriftScanResult(
        findings=(
            DriftFinding(path="a.py", hook="ruff-format", change_kind="formatting"),
            DriftFinding(path="b.md", hook="mdformat", change_kind="content"),
        ),
        problems=("mdformat could not be launched",),
    )
    report = format_drift_report(result)
    assert "a.py: ruff-format would rewrite it (formatting)" in report
    assert "b.md: mdformat would rewrite it (content)" in report
    assert "problem: mdformat could not be launched" in report


def test_format_drift_report_clean_message() -> None:
    report = format_drift_report(DriftScanResult(findings=(), problems=()))
    assert report == "gate formatter pre-flight: no tracked file would be rewritten"


def test_drift_result_to_dict_round_trips() -> None:
    result = DriftScanResult(
        findings=(DriftFinding(path="a.py", hook="ruff-check", change_kind="content"),),
        problems=("p",),
    )
    assert drift_result_to_dict(result) == {
        "findings": [{"path": "a.py", "hook": "ruff-check", "change_kind": "content"}],
        "problems": ["p"],
    }


def test_main_exit_codes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    results = iter(
        [
            DriftScanResult(findings=(), problems=()),
            DriftScanResult(
                findings=(
                    DriftFinding(
                        path="a.py", hook="ruff-format", change_kind="formatting"
                    ),
                ),
                problems=(),
            ),
            DriftScanResult(findings=(), problems=("not a repo",)),
        ]
    )
    monkeypatch.setattr(
        gate_format_drift, "scan_gate_formatter_drift", lambda _: next(results)
    )

    assert main(["--repo", "."]) == 0
    assert "no tracked file would be rewritten" in capsys.readouterr().out

    assert main(["--repo", ".", "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["findings"][0]["hook"] == "ruff-format"

    assert main(["--repo", "."]) == 2
    assert "problem: not a repo" in capsys.readouterr().out


# --- mirror-based scan with stubbed hook commands -------------------------


def _stub_probe(
    monkeypatch: pytest.MonkeyPatch,
    commands: Mapping[str, Sequence[str]],
) -> None:
    hooks = {
        name: _HookSpec(
            command=tuple(commands.get(name, _python_hook("pass"))),
            timeout=30.0,
        )
        for name in REWRITING_HOOKS
    }
    monkeypatch.setattr(
        gate_format_drift, "_probe_hook_commands", lambda *_a, **_kw: hooks
    )


def test_scan_reports_drift_without_writing_the_source_repo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo, {"a.py": "x = 1\n", "keep.txt": "clean\n"})
    _stub_probe(
        monkeypatch,
        {
            "trailing-whitespace": _python_hook(
                "from pathlib import Path; Path('a.py').write_text('x = 1  \\n')"
            ),
            # Runs after trailing-whitespace: it must see the baseline, not
            # the previous hook's output, or it exits 3 and adds a problem.
            "ruff-format": _python_hook(
                "import sys; from pathlib import Path; "
                "sys.exit(0 if Path('a.py').read_text() == 'x = 1\\n' else 3)"
            ),
        },
    )

    result = scan_gate_formatter_drift(repo)

    assert result.problems == ()
    assert result.findings == (
        DriftFinding(path="a.py", hook="trailing-whitespace", change_kind="formatting"),
    )
    assert (repo / "a.py").read_text(encoding="utf-8") == "x = 1\n"
    assert not (repo / ".git" / "index.lock").exists()


def test_scan_reports_missing_and_unlaunchable_hooks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo, {"a.py": "x = 1\n"})
    hooks: dict[str, _HookSpec] = {
        "trailing-whitespace": _HookSpec(
            command=("/nonexistent/gate-tool",), timeout=30.0
        )
    }
    monkeypatch.setattr(
        gate_format_drift, "_probe_hook_commands", lambda *_a, **_kw: hooks
    )

    result = scan_gate_formatter_drift(repo)

    assert result.findings == ()
    assert any("could not be launched" in problem for problem in result.problems)
    assert any(
        "no gate command was resolved for hook end-of-file-fixer" in problem
        for problem in result.problems
    )


def test_scan_reports_a_missing_repository(tmp_path: Path) -> None:
    result = scan_gate_formatter_drift(tmp_path / "does-not-exist")
    assert result.findings == ()
    assert len(result.problems) == 1


def test_scan_reports_a_failed_hook_that_rewrote_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo, {"a.py": "x = 1\n"})
    _stub_probe(
        monkeypatch,
        {
            "mdformat": _python_hook(
                "import sys; sys.stderr.write('bad plugin'); sys.exit(1)"
            )
        },
    )

    result = scan_gate_formatter_drift(repo)

    assert result.findings == ()
    assert any(
        "mdformat exited 1 without rewriting any file" in problem
        and "bad plugin" in problem
        for problem in result.problems
    )


# --- real hook commands through crackerjack --------------------------------


def test_real_scan_distinguishes_canonical_files_from_drift(tmp_path: Path) -> None:
    """End-to-end: the gate's own resolved commands run in the mirror."""
    drifted = tmp_path / "drifted"
    _init_repo(
        drifted,
        {
            "a.py": "x = 1   \n",
            "b.json": '{"b": 1, "a": 2}\n',
            "clean.md": "# Title\n\nhello\n",
            "d.txt": "\x74eh  \n",
        },
    )

    result = scan_gate_formatter_drift(drifted)

    assert result.problems == ()
    flagged = {(finding.path, finding.hook) for finding in result.findings}
    assert ("a.py", "trailing-whitespace") in flagged
    assert ("b.json", "format-json") in flagged
    assert ("d.txt", "codespell") in flagged
    assert all(finding.path != "clean.md" for finding in result.findings)
    assert (drifted / "a.py").read_text(encoding="utf-8") == "x = 1   \n"
    assert (drifted / "b.json").read_text(encoding="utf-8") == '{"b": 1, "a": 2}\n'


def test_real_scan_reports_a_canonical_repository_clean(tmp_path: Path) -> None:
    clean = tmp_path / "clean"
    _init_repo(
        clean,
        {
            "a.py": "x = 1\n",
            "b.json": '{\n  "a": 2,\n  "b": 1\n}\n',
            "c.md": "# T\n\nhello\n",
            "d.txt": "hello\n",
        },
    )

    result = scan_gate_formatter_drift(clean)

    assert result.problems == ()
    assert result.findings == ()
