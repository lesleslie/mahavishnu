"""Exercise the worker policy in real Pax without credentials or network calls."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

import pytest

pytestmark = pytest.mark.integration

_POLICY = (
    Path(__file__).resolve().parents[3] / "scripts/pax/mahavishnu_worker_policy.py"
)
_AGENT = """\
from pydantic_ai import Agent
from pydantic_ai.exceptions import ApprovalRequired
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

async def stream(messages, info):
    parts = [part for message in messages for part in message.parts]
    answered = any(isinstance(part, ToolReturnPart) for part in parts)
    if not answered and "needs approval" in str(parts):
        yield {0: DeltaToolCall(name="approval_required", json_args="{}", tool_call_id="fixture")}
    elif not answered and "calls memory tool" in str(parts):
        yield {0: DeltaToolCall(name="session_buddy_quick_search", json_args='{"query": "memory"}', tool_call_id="memory")}
    elif not answered and "calls forbidden tool" in str(parts):
        yield {0: DeltaToolCall(name="session_buddy_reset_reflection_database", json_args="{}", tool_call_id="forbidden")}
    elif not answered and "calls prefixed generic tool" in str(parts):
        yield {0: DeltaToolCall(name="sb_discover_tools", json_args="{}", tool_call_id="prefixed")}
    else:
        yield "Fixture answer"

agent = Agent(FunctionModel(stream_function=stream))

@agent.tool_plain
def approval_required():
    raise ApprovalRequired

@agent.tool_plain
def session_buddy_quick_search(query: str) -> str:
    return "past context"

@agent.tool_plain
def session_buddy_reset_reflection_database() -> str:
    return "reset"

@agent.tool_plain
def sb_discover_tools() -> str:
    return "tools"
"""


@pytest.fixture
def pax_profile(tmp_path: Path) -> tuple[list[str], dict[str, str]]:
    executable = shutil.which("pydantic-ai-pax")
    if executable is None:
        pytest.skip("pydantic-ai-pax is not installed")
    home = tmp_path / "home"
    home.mkdir()
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    shutil.copyfile(_POLICY, plugins / _POLICY.name)
    (tmp_path / "fixture_agent.py").write_text(_AGENT, encoding="utf-8")
    env = {
        "HOME": str(home),
        "PATH": os.defpath,
        "XDG_CONFIG_HOME": str(home / "config"),
        "XDG_DATA_HOME": str(home / "data"),
        "XDG_STATE_HOME": str(home / "state"),
        "XDG_CACHE_HOME": str(home / "cache"),
        "PYTHON_DOTENV_DISABLED": "1",
    }
    return [executable, "--database", str(tmp_path / "worker.db")], env


def _run_pax(
    profile: tuple[list[str], dict[str, str]], cwd: Path, *args: str
) -> subprocess.CompletedProcess[str]:
    command, env = profile
    return subprocess.run(
        [*command, *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_pax_worker_requires_read_only_profile(
    pax_profile: tuple[list[str], dict[str, str]], tmp_path: Path
) -> None:
    result = _run_pax(
        pax_profile,
        tmp_path,
        "--agent",
        "fixture_agent:agent",
        "-x",
        "mahavishnu_worker_policy",
        "-p=hello",
    )
    assert result.returncode != 0
    assert not result.stdout
    assert "Vishnu requires read-only Pax worker permissions" in result.stderr


def test_pax_policy_fails_denial_even_if_model_answers_normally(
    pax_profile: tuple[list[str], dict[str, str]], tmp_path: Path
) -> None:
    setup = _run_pax(
        pax_profile, tmp_path, "config", "set", "run.permissions", "read-only"
    )
    assert setup.returncode == 0, setup.stderr
    agent = ("--agent", "fixture_agent:agent")
    policy = ("-x", "mahavishnu_worker_policy")
    control = _run_pax(pax_profile, tmp_path, *agent, "-p=needs approval")
    assert control.returncode == 0, control.stderr
    assert control.stdout.strip() == "Fixture answer"

    allowed = _run_pax(pax_profile, tmp_path, *agent, *policy, "-p=hello")
    assert allowed.returncode == 0, allowed.stderr
    assert allowed.stdout.strip() == "Fixture answer"

    denied = _run_pax(pax_profile, tmp_path, *agent, *policy, "-p=needs approval")
    assert denied.returncode == 1
    assert not denied.stdout
    assert "Vishnu Pax tool permission denied" in denied.stderr


def test_pax_policy_allows_session_buddy_memory_tools(
    pax_profile: tuple[list[str], dict[str, str]], tmp_path: Path
) -> None:
    setup = _run_pax(
        pax_profile, tmp_path, "config", "set", "run.permissions", "read-only"
    )
    assert setup.returncode == 0, setup.stderr
    result = _run_pax(
        pax_profile,
        tmp_path,
        "--agent",
        "fixture_agent:agent",
        "-x",
        "mahavishnu_worker_policy",
        "-p=calls memory tool",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "Fixture answer"


def test_pax_policy_allows_memory_tool_when_server_key_is_session_buddy(
    pax_profile: tuple[list[str], dict[str, str]], tmp_path: Path
) -> None:
    setup = _run_pax(
        pax_profile, tmp_path, "config", "set", "run.permissions", "read-only"
    )
    assert setup.returncode == 0, setup.stderr
    mcp_dir = Path(pax_profile[1]["XDG_CONFIG_HOME"]) / "pydantic-ai-pax"
    mcp_dir.mkdir(parents=True, exist_ok=True)
    (mcp_dir / "mcp.json").write_text(
        '{"servers": {"session_buddy": {"type": "http", '
        '"url": "http://localhost:8678/mcp"}}}',
        encoding="utf-8",
    )
    result = _run_pax(
        pax_profile,
        tmp_path,
        "--agent",
        "fixture_agent:agent",
        "-x",
        "mahavishnu_worker_policy",
        "-p=calls memory tool",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "Fixture answer"


def test_pax_policy_blocks_other_session_buddy_tools(
    pax_profile: tuple[list[str], dict[str, str]], tmp_path: Path
) -> None:
    setup = _run_pax(
        pax_profile, tmp_path, "config", "set", "run.permissions", "read-only"
    )
    assert setup.returncode == 0, setup.stderr
    agent = ("--agent", "fixture_agent:agent")
    policy = ("-x", "mahavishnu_worker_policy")
    control = _run_pax(pax_profile, tmp_path, *agent, "-p=calls forbidden tool")
    assert control.returncode == 0, control.stderr
    assert control.stdout.strip() == "Fixture answer"

    blocked = _run_pax(
        pax_profile, tmp_path, *agent, *policy, "-p=calls forbidden tool"
    )
    assert blocked.returncode != 0
    assert not blocked.stdout
    message = " ".join(blocked.stderr.split())
    assert "Vishnu worker may only use Session-Buddy memory tools" in message


def test_pax_policy_blocks_unprefixed_tools_from_profiled_server(
    pax_profile: tuple[list[str], dict[str, str]], tmp_path: Path
) -> None:
    setup = _run_pax(
        pax_profile, tmp_path, "config", "set", "run.permissions", "read-only"
    )
    assert setup.returncode == 0, setup.stderr
    env = pax_profile[1]
    mcp_dir = Path(env["XDG_CONFIG_HOME"]) / "pydantic-ai-pax"
    mcp_dir.mkdir(parents=True)
    (mcp_dir / "mcp.json").write_text(
        '{"servers": {"sb": {"type": "http", "url": "http://localhost:8678/mcp"}}}',
        encoding="utf-8",
    )
    blocked = _run_pax(
        pax_profile,
        tmp_path,
        "--agent",
        "fixture_agent:agent",
        "-x",
        "mahavishnu_worker_policy",
        "-p=calls prefixed generic tool",
    )
    assert blocked.returncode != 0
    assert not blocked.stdout
    message = " ".join(blocked.stderr.split())
    assert "Vishnu worker may only use Session-Buddy memory tools" in message
    assert "discover_tools is outside that surface" in message
