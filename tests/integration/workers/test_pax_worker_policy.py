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
    if "needs approval" in str(parts) and not any(
        isinstance(part, ToolReturnPart) for part in parts
    ):
        yield {0: DeltaToolCall(name="approval_required", json_args="{}", tool_call_id="fixture")}
    else:
        yield "Fixture answer"

agent = Agent(FunctionModel(stream_function=stream))

@agent.tool_plain
def approval_required():
    raise ApprovalRequired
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
