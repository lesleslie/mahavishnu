from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DIRECT_IMPORT_TARGETS = (
    ("examples/quick_test_with_path.py", "scripts.bodai_paths", True, False),
    ("examples/quickstart_oneiric.py", "mahavishnu.core.oneiric_client", False, False),
    ("examples/test_hotstore_direct.py", "scripts.bodai_paths", True, False),
    ("monitoring/backup_system.py", "scripts.bodai_paths", True, True),
)
TRANSCRIPT_FILENAME = "45398f7f-1e89-4d8a-8826-9d4424c61559.jsonl"


@pytest.mark.parametrize(
    ("relative_path", "stop_module", "include_import", "stub_scheduler"),
    DIRECT_IMPORT_TARGETS,
)
def test_direct_script_bootstraps_imports_from_outside_checkout(
    relative_path: str,
    stop_module: str,
    include_import: bool,
    stub_scheduler: bool,
    tmp_path: Path,
) -> None:
    script_path = REPO_ROOT / relative_path
    runner = """
import ast
import sys
import types
from pathlib import Path

target = Path(sys.argv[1])
stop_module, include_import, stub_scheduler = sys.argv[2:]
if stub_scheduler == "yes":
    apscheduler = types.ModuleType("apscheduler")
    apscheduler.__path__ = []
    schedulers = types.ModuleType("apscheduler.schedulers")
    schedulers.__path__ = []
    asyncio_module = types.ModuleType("apscheduler.schedulers.asyncio")
    asyncio_module.AsyncIOScheduler = type("AsyncIOScheduler", (), {})
    sys.modules["apscheduler"] = apscheduler
    sys.modules["apscheduler.schedulers"] = schedulers
    sys.modules["apscheduler.schedulers.asyncio"] = asyncio_module

source = target.read_text()
tree = ast.parse(source)
cutoff = None
for node in tree.body:
    if isinstance(node, ast.ImportFrom) and node.module == stop_module:
        cutoff = node.end_lineno if include_import == "yes" else node.lineno - 1
        break
if cutoff is None:
    raise AssertionError(f"Could not find import for {stop_module}")

sys.path.insert(0, str(target.parent))
namespace = {"__file__": str(target), "__name__": "script_import_smoke"}
exec(compile("\\n".join(source.splitlines()[:cutoff]), str(target), "exec"), namespace)
if stop_module == "scripts.bodai_paths":
    helper_path = Path(sys.modules[stop_module].__file__).resolve()
    helper_path.relative_to(target.resolve().parents[1])
else:
    repo_root = target.resolve().parents[1]
    if str(repo_root) not in sys.path:
        raise AssertionError(f"Repo root was not added to sys.path: {repo_root}")
"""

    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-c",
            runner,
            str(script_path),
            stop_module,
            "yes" if include_import else "no",
            "yes" if stub_scheduler else "no",
        ],
        cwd=tmp_path,
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr


def test_transcript_analyzer_default_uses_checkout_slug_from_any_cwd(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    project_slug = REPO_ROOT.as_posix().replace("/", "-")
    transcript_dir = home / ".claude" / "projects" / project_slug
    transcript_dir.mkdir(parents=True)
    transcript = transcript_dir / TRANSCRIPT_FILENAME
    transcript.write_text(
        json.dumps(
            {
                "timestamp": "2026-11-25T00:00:00Z",
                "message": {"usage": {"input_tokens": 2, "output_tokens": 1}},
            }
        )
        + "\n"
    )

    env = os.environ.copy()
    env["HOME"] = str(home)
    env.pop("CLAUDE_TRANSCRIPT_DIR", None)
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/analyze_session_transcripts.py")],
        cwd=tmp_path,
        capture_output=True,
        check=False,
        env=env,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert TRANSCRIPT_FILENAME in result.stdout
    assert "Tokens: 3" in result.stdout
