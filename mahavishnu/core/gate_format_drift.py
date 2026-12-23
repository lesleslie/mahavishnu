"""Read-only pre-flight for gate formatter drift.

The merge gate runs formatting hooks that rewrite tracked files in place:
``trailing-whitespace``, ``end-of-file-fixer``, ``format-json``,
``codespell`` (``--write-changes``), ``ruff-check`` (``--fix``),
``ruff-format`` and ``mdformat``. When a tracked file is committed in a
form one of those hooks changes, the gate rewrites it in the worktree and
the file is dirty again on every merge. Stage 4's rebase runs without an
autostash, so the pipeline stops there before it can land anything.

This module answers, without writing to the repository under test: which
tracked files would the gate's rewriting hooks change, which hook changes
each one, and whether the change is formatting or content. It mirrors the
gate rather than approximating it: the tracked files are copied into a
temporary git repository and the gate's own hook commands -- resolved
through ``crackerjack.config.tool_commands`` -- run there. The real
checkout is only read.

Not covered: hooks that rewrite manifests rather than formatters (for
example ``uv-lock``), plugin-provided hooks, and tracked symlinks (skipped
so a formatter cannot follow a link out of the temporary mirror).
"""

from __future__ import annotations

import argparse
import ast
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

ChangeKind = Literal["formatting", "content"]

#: The fast hooks that rewrite tracked files in place. The handoff named
#: the five formatters; ``codespell`` and ``ruff-check`` also write, so a
#: pre-flight that skipped them would report clean and still leave a dirty
#: tree for stage 4.
REWRITING_HOOKS: tuple[str, ...] = (
    "trailing-whitespace",
    "end-of-file-fixer",
    "format-json",
    "codespell",
    "ruff-check",
    "ruff-format",
    "mdformat",
)

_HOOK_ORDER: dict[str, int] = {
    name: index for index, name in enumerate(REWRITING_HOOKS)
}

#: Git environment variables that would redirect a git command in the
#: temporary mirror at the real repository (or its index).
_GIT_LOCATION_VARIABLES: tuple[str, ...] = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
)

_GIT_TIMEOUT_SECONDS = 120.0
_PROBE_TIMEOUT_SECONDS = 120.0
_DEFAULT_HOOK_TIMEOUT_SECONDS = 300.0
_OUTPUT_TAIL_CHARS = 300
_MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})

#: Resolves the exact command the gate would run for each hook, in the
#: context of the mirrored checkout, using crackerjack's own builder.
_PROBE_SCRIPT = """
import json
import sys
from pathlib import Path

from crackerjack.config.hooks import FAST_HOOKS
from crackerjack.config.tool_commands import get_tool_command

work = Path(sys.argv[1])
out_path = Path(sys.argv[2])
names = sys.argv[3:]
by_name = {hook.name: hook for hook in FAST_HOOKS}
payload = {}
for name in names:
    hook = by_name.get(name)
    payload[name] = {
        "command": get_tool_command(name, pkg_path=work),
        "timeout": float(hook.timeout) if hook is not None else 300.0,
    }
out_path.write_text(json.dumps(payload), encoding="utf-8")
"""


@dataclass(frozen=True, slots=True)
class DriftFinding:
    """One tracked file a rewriting gate hook would change."""

    path: str
    hook: str
    change_kind: ChangeKind


@dataclass(frozen=True, slots=True)
class DriftScanResult:
    """What the scan found, and what it could not check."""

    findings: tuple[DriftFinding, ...]
    problems: tuple[str, ...]


class _ScanUnavailableError(RuntimeError):
    """The scan could not run at all."""


@dataclass(frozen=True, slots=True)
class _HookSpec:
    command: tuple[str, ...]
    timeout: float


def drift_result_to_dict(result: DriftScanResult) -> dict[str, object]:
    """JSON-serialisable view of a scan result."""
    return {
        "findings": [
            {
                "path": finding.path,
                "hook": finding.hook,
                "change_kind": finding.change_kind,
            }
            for finding in result.findings
        ],
        "problems": list(result.problems),
    }


def format_drift_report(result: DriftScanResult) -> str:
    """Human-readable lines naming each file, its hook and the kind of change."""
    lines = [
        f"{finding.path}: {finding.hook} would rewrite it ({finding.change_kind})"
        for finding in result.findings
    ]
    lines.extend(f"problem: {problem}" for problem in result.problems)
    if not lines:
        return "gate formatter pre-flight: no tracked file would be rewritten"
    return "\n".join(lines)


def scan_gate_formatter_drift(repo_root: Path) -> DriftScanResult:
    """Report tracked files the gate's rewriting hooks would change.

    Reads ``repo_root`` only; all rewriting happens in a temporary mirror.
    Raises nothing for a missing repository or tool: those are returned as
    ``problems`` so a caller can report them without crashing.
    """
    root = Path(repo_root).resolve()
    try:
        tracked = _tracked_files(root)
    except _ScanUnavailableError as exc:
        return DriftScanResult(findings=(), problems=(str(exc),))
    if not tracked:
        return DriftScanResult(findings=(), problems=())

    env = _hook_environment(root)
    with tempfile.TemporaryDirectory(prefix="gate-format-drift-") as raw_tmp:
        tmp = Path(raw_tmp)
        mirror = tmp / "repo"
        mirror.mkdir()
        try:
            baseline = _build_mirror(root, mirror, tracked, env)
            if not baseline:
                return DriftScanResult(findings=(), problems=())
            hooks = _probe_hook_commands(mirror, env, tmp / "hook-commands.json")
        except _ScanUnavailableError as exc:
            return DriftScanResult(findings=(), problems=(str(exc),))
        findings, problems = _run_hooks(mirror, baseline, env, hooks)

    findings.sort(key=lambda finding: (finding.path, _HOOK_ORDER[finding.hook]))
    return DriftScanResult(findings=tuple(findings), problems=tuple(problems))


def main(argv: Sequence[str] | None = None) -> int:
    """Command-line entry point. 0 clean, 1 drift found, 2 scan problems."""
    parser = argparse.ArgumentParser(
        prog="python -m mahavishnu.core.gate_format_drift",
        description=(
            "Report tracked files the crackerjack gate's rewriting hooks "
            "would change (read-only)."
        ),
    )
    _ = parser.add_argument(
        "--repo",
        type=Path,
        default=Path.cwd(),
        help="Repository to scan (default: current directory)",
    )
    _ = parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Emit findings as JSON",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    result = scan_gate_formatter_drift(args.repo)
    if args.json_output:
        print(json.dumps(drift_result_to_dict(result), indent=2, sort_keys=True))
    else:
        print(format_drift_report(result))
    if result.findings:
        return 1
    if result.problems:
        return 2
    return 0


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    for variable in _GIT_LOCATION_VARIABLES:
        env.pop(variable, None)
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_PAGER"] = "cat"
    return env


def _hook_environment(root: Path) -> dict[str, str]:
    env = _git_env()
    bin_dirs: list[str] = []
    for candidate in (root / ".venv" / "bin", Path(sys.executable).parent):
        if candidate.is_dir():
            text = str(candidate)
            if text not in bin_dirs:
                bin_dirs.append(text)
    existing_path = env.get("PATH", "")
    env["PATH"] = (
        os.pathsep.join([*bin_dirs, existing_path])
        if existing_path
        else os.pathsep.join(bin_dirs)
    )
    return env


def _tracked_files(root: Path) -> list[str]:
    try:
        proc = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=root,
            env=_git_env(),
            capture_output=True,
            check=False,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise _ScanUnavailableError(
            f"could not list tracked files in {root}: {exc}"
        ) from exc
    if proc.returncode != 0:
        stderr = _tail(proc.stderr.decode("utf-8", errors="replace"))
        raise _ScanUnavailableError(
            f"git ls-files failed in {root} (exit {proc.returncode}): {stderr}"
        )
    return sorted(os.fsdecode(raw) for raw in proc.stdout.split(b"\0") if raw)


def _build_mirror(
    root: Path, mirror: Path, tracked: Sequence[str], env: Mapping[str, str]
) -> dict[str, bytes]:
    baseline: dict[str, bytes] = {}
    for relative in tracked:
        source = root / relative
        if source.is_symlink() or not source.is_file():
            continue
        data = source.read_bytes()
        destination = mirror / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        _ = destination.write_bytes(data)
        baseline[relative] = data
    if not baseline:
        return baseline
    for command in (["git", "init", "-q"], ["git", "add", "-f", "-A"]):
        try:
            proc = subprocess.run(
                command,
                cwd=mirror,
                env=dict(env),
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
                timeout=_GIT_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise _ScanUnavailableError(
                f"could not prepare the temporary mirror: {exc}"
            ) from exc
        if proc.returncode != 0:
            raise _ScanUnavailableError(
                "could not prepare the temporary mirror "
                f"({command[1]} {command[2]}): {_tail(proc.stderr)}"
            )
    return baseline


def _probe_hook_commands(
    mirror: Path, env: Mapping[str, str], out_path: Path
) -> dict[str, _HookSpec]:
    command = [
        sys.executable,
        "-c",
        _PROBE_SCRIPT,
        str(mirror),
        str(out_path),
        *REWRITING_HOOKS,
    ]
    try:
        proc = subprocess.run(
            command,
            cwd=mirror,
            env=dict(env),
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=_PROBE_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise _ScanUnavailableError(
            f"could not resolve gate hook commands: {exc}"
        ) from exc
    if proc.returncode != 0 or not out_path.is_file():
        raise _ScanUnavailableError(
            "could not resolve gate hook commands with crackerjack "
            f"(exit {proc.returncode}): {_tail(proc.stderr)}"
        )
    try:
        payload = json.loads(out_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise _ScanUnavailableError(
            f"could not read resolved gate hook commands: {exc}"
        ) from exc
    hooks: dict[str, _HookSpec] = {}
    if not isinstance(payload, dict):
        return hooks
    for name in REWRITING_HOOKS:
        raw = payload.get(name)
        if not isinstance(raw, dict):
            continue
        raw_command = raw.get("command")
        if not isinstance(raw_command, list) or not raw_command:
            continue
        timeout = raw.get("timeout")
        hooks[name] = _HookSpec(
            command=tuple(str(part) for part in raw_command),
            timeout=(
                float(timeout)
                if isinstance(timeout, (int, float))
                else _DEFAULT_HOOK_TIMEOUT_SECONDS
            ),
        )
    return hooks


def _run_hooks(
    mirror: Path,
    baseline: Mapping[str, bytes],
    env: Mapping[str, str],
    hooks: Mapping[str, _HookSpec],
) -> tuple[list[DriftFinding], list[str]]:
    findings: list[DriftFinding] = []
    problems: list[str] = []
    for name in REWRITING_HOOKS:
        spec = hooks.get(name)
        if spec is None:
            problems.append(f"no gate command was resolved for hook {name}")
            continue
        proc, timed_out, launch_error = _execute_hook(spec, mirror, env)
        if launch_error is not None:
            problems.append(launch_error)
            continue
        changed = _changed_paths(mirror, env)
        if changed is None:
            problems.append(f"could not inspect the mirror after {name} ran")
            continue
        for relative in changed:
            before = baseline.get(relative)
            if before is None:
                continue
            target = mirror / relative
            after = (
                target.read_bytes()
                if target.is_file() and not target.is_symlink()
                else b""
            )
            findings.append(
                DriftFinding(
                    path=relative,
                    hook=name,
                    change_kind=_classify_change(relative, before, after),
                )
            )
        if changed:
            _restore_files(mirror, baseline, changed)
        if timed_out:
            problems.append(
                f"{name} timed out after {spec.timeout:g}s in the mirrored tree"
            )
        elif proc is not None and not changed and proc.returncode != 0:
            output = proc.stderr or proc.stdout or ""
            problems.append(
                f"{name} exited {proc.returncode} without rewriting any file: "
                f"{_tail(output)}"
            )
    return findings, problems


def _execute_hook(
    spec: _HookSpec, mirror: Path, env: Mapping[str, str]
) -> tuple[subprocess.CompletedProcess[str] | None, bool, str | None]:
    try:
        proc = subprocess.run(
            list(spec.command),
            cwd=mirror,
            env=dict(env),
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=spec.timeout,
        )
    except subprocess.TimeoutExpired:
        return None, True, None
    except OSError as exc:
        return None, False, f"{spec.command[0]} could not be launched: {exc}"
    return proc, False, None


def _changed_paths(mirror: Path, env: Mapping[str, str]) -> list[str] | None:
    try:
        proc = subprocess.run(
            ["git", "--no-pager", "diff", "--name-only", "-z"],
            cwd=mirror,
            env=dict(env),
            capture_output=True,
            check=False,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    if proc.returncode != 0:
        return None
    return sorted(os.fsdecode(raw) for raw in proc.stdout.split(b"\0") if raw)


def _restore_files(
    mirror: Path, baseline: Mapping[str, bytes], changed: Sequence[str]
) -> None:
    for relative in changed:
        data = baseline.get(relative)
        if data is None:
            continue
        target = mirror / relative
        if target.is_symlink():
            target.unlink()
        target.parent.mkdir(parents=True, exist_ok=True)
        _ = target.write_bytes(data)


def _classify_change(path: str, before: bytes, after: bytes) -> ChangeKind:
    """Whether the rewrite preserves what the file says (formatting) or not."""
    if _without_whitespace(before) == _without_whitespace(after):
        return "formatting"
    suffix = Path(path).suffix.lower()
    if suffix == ".py" and _same_python_ast(before, after):
        return "formatting"
    if suffix == ".json" and _same_json_value(before, after):
        return "formatting"
    if suffix in _MARKDOWN_SUFFIXES and _same_markdown_rendering(before, after):
        return "formatting"
    return "content"


def _without_whitespace(data: bytes) -> bytes:
    return b"".join(data.split())


def _same_python_ast(before: bytes, after: bytes) -> bool:
    try:
        before_tree = ast.parse(before.decode("utf-8"))
        after_tree = ast.parse(after.decode("utf-8"))
    except SyntaxError, UnicodeDecodeError, ValueError, RecursionError:
        return False
    return ast.dump(before_tree, include_attributes=False) == ast.dump(
        after_tree, include_attributes=False
    )


def _same_json_value(before: bytes, after: bytes) -> bool:
    try:
        before_value = json.loads(before.decode("utf-8"))
        after_value = json.loads(after.decode("utf-8"))
    except ValueError, UnicodeDecodeError:
        return False
    return bool(before_value == after_value)


def _same_markdown_rendering(before: bytes, after: bytes) -> bool:
    try:
        from crackerjack.tools.mdformat_wrapper import _rendering_changes

        return not _rendering_changes(before.decode("utf-8"), after.decode("utf-8"))
    except ImportError, ValueError, TypeError, KeyError, AttributeError, RuntimeError:
        # Unknown rendering counts as content: crackerjack/markdown_it may
        # be missing, the bytes may not decode, or markdown-it may reject
        # the document or a rule name.
        return False


def _tail(text: str) -> str:
    collapsed = " ".join(text.split())
    if not collapsed:
        return "<no output>"
    if len(collapsed) <= _OUTPUT_TAIL_CHARS:
        return collapsed
    return collapsed[-_OUTPUT_TAIL_CHARS:]


if __name__ == "__main__":
    raise SystemExit(main())
