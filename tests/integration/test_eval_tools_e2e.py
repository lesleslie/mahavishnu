"""End-to-end tests for the eval MCP tool group (REQ-EVAL-005).

Four gates, each one a claim the plan makes about the feature:

- **e1** — all three tools return non-empty results in the happy path.
- **e2** — ``eval_run_suite`` returns ``{"status": "error", "error":
  "evaluation disabled"}`` when evaluation is disabled.
- **e3** — the raw FastMCP ``tools/list`` is empty for the eval tools
  under the ``minimal`` tool profile (and populated under ``standard``).
- **e4** — ``eval_run_suite`` completes without an ``EvalPool`` being
  spawned: the Phase 1 tools call the engine directly.

The tests drive the real registration path against a real FastMCP
server and call the tools through the MCP call surface, so a broken
registration or a broken schema fails here rather than in production.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from mcp_common.fastmcp import FastMCP
from mcp_common.tools.dispatch import _apply_tool_profile
import pytest

from mahavishnu.core.eval.settings import EvalSettings
from mahavishnu.mcp.tools.eval_tools import register_eval_tools
from mahavishnu.mcp.tools.profiles import (
    MAHAVISHNU_MANDATORY_GROUPS,
    PROFILE_REGISTRATIONS,
    settings_yaml_loader,
)

if TYPE_CHECKING:
    from pathlib import Path

    from mahavishnu.core.eval.engine import EvalRunResult, EvalSuite

# req: REQ-EVAL-005

#: The three tool names the group registers.
EVAL_TOOL_NAMES = frozenset({"eval_register_dataset", "eval_run_suite", "eval_get_run"})


def _eval_settings(tmp_path: Path, *, enabled: bool = True) -> EvalSettings:
    """Build eval settings pointing at a temporary run store."""
    return EvalSettings(
        enabled=enabled,
        db_path=str(tmp_path / "runs.sqlite"),
        dataset_root=str(tmp_path),
        default_model_backend="mahavishnu.mock",
        default_scorers=["mahavishnu.exact_match"],
    )


def _dataset(tmp_path: Path, *, cases: int = 2) -> Path:
    """Write a JSONL dataset of ``cases`` echo cases and return its path."""
    path = tmp_path / "cases.jsonl"
    lines = [
        json.dumps(
            {"id": f"c{index}", "input": f"ping-{index}", "expected": f"ping-{index}"}
        )
        for index in range(cases)
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _install_settings(monkeypatch: pytest.MonkeyPatch, settings: EvalSettings) -> None:
    """Point the eval settings accessor at the given settings.

    The tools resolve ``get_eval_settings`` at call time, so patching
    the module attribute is enough.
    """
    monkeypatch.setattr(
        "mahavishnu.core.eval.settings.get_eval_settings",
        lambda: settings,
    )


async def _call(mcp: FastMCP, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Call a tool and return its structured result."""
    result = await mcp.call_tool(name, arguments)
    assert result.structured_content is not None
    return dict(result.structured_content)


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-005"])
async def test_e1_all_three_tools_return_non_empty_results(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """All three tools return non-empty results in the happy path."""
    _install_settings(monkeypatch, _eval_settings(tmp_path))

    mcp = FastMCP(name="eval-e2e")
    assert register_eval_tools(mcp) is True

    tool_names = {tool.name for tool in await mcp.list_tools()}
    assert tool_names >= EVAL_TOOL_NAMES

    dataset = _dataset(tmp_path)

    registered = await _call(mcp, "eval_register_dataset", {"path": str(dataset)})
    assert registered["status"] == "ok"
    assert registered["cases"] == 2
    assert registered["content_hash"]

    ran = await _call(
        mcp,
        "eval_run_suite",
        {"suite": str(dataset), "model": "mahavishnu.mock"},
    )
    assert ran["status"] == "completed"
    assert ran["run_id"]
    assert ran["summary"]["total_cases"] == 2

    # The run writes its Markdown report, and the tool names it (not the
    # server's absolute path) under the store's reports directory.
    assert ran["report_path"] == f"{ran['run_id']}.md"
    report_path = tmp_path / "reports" / ran["report_path"]
    assert report_path.exists()
    document = report_path.read_text(encoding="utf-8")
    assert ran["run_id"] in document
    assert "## Summary" in document

    fetched = await _call(mcp, "eval_get_run", {"run_id": ran["run_id"]})
    assert fetched["run_id"] == ran["run_id"]
    assert len(fetched["case_results"]) == 2
    assert len(fetched["scores"]) == 2


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-005"])
async def test_configured_model_pricing_reaches_the_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The settings' token prices are applied to the suite's model config."""
    settings = _eval_settings(tmp_path).model_copy(
        update={
            "model_input_cost_per_1k_tokens": 1000.0,
            "model_output_cost_per_1k_tokens": 1000.0,
        }
    )
    _install_settings(monkeypatch, settings)

    mcp = FastMCP(name="eval-priced")
    register_eval_tools(mcp)
    dataset = _dataset(tmp_path)

    ran = await _call(
        mcp,
        "eval_run_suite",
        {"suite": str(dataset), "model": "mahavishnu.mock"},
    )
    assert ran["status"] == "completed"
    assert ran["summary"]["cost_usd"] == pytest.approx(4.0)


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-005"])
async def test_e2_disabled_evaluation_returns_the_disabled_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """With evaluation disabled, the tool reports "evaluation disabled".

    The tool is registered while evaluation is enabled and the setting
    is then turned off — that is the state a server reaches when eval
    is switched off mid-flight. The body must refuse the run rather
    than spend budget.
    """
    _install_settings(monkeypatch, _eval_settings(tmp_path, enabled=True))

    mcp = FastMCP(name="eval-disabled")
    register_eval_tools(mcp)

    _install_settings(monkeypatch, _eval_settings(tmp_path, enabled=False))

    dataset = _dataset(tmp_path)
    result = await _call(
        mcp,
        "eval_run_suite",
        {"suite": str(dataset), "model": "mahavishnu.mock"},
    )
    assert result == {"status": "error", "error": "evaluation disabled"}


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-005"])
async def test_registration_is_skipped_when_evaluation_is_disabled(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A disabled evaluation registers no tools at all.

    The registration gate and the body guard are different contracts:
    the gate keeps the tools out of ``tools/list``; the body guard
    covers a server whose setting changes after registration.
    """
    _install_settings(monkeypatch, _eval_settings(tmp_path, enabled=False))

    mcp = FastMCP(name="eval-not-registered")
    assert register_eval_tools(mcp) is False

    tool_names = {tool.name for tool in await mcp.list_tools()}
    assert not tool_names & EVAL_TOOL_NAMES


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-005"])
async def test_e3_minimal_profile_registers_no_eval_tools(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The minimal profile registers no eval tools; standard does."""
    _install_settings(monkeypatch, _eval_settings(tmp_path))

    async def _run_profile(profile: str) -> tuple[set[str], set[str]]:
        """Apply a profile and report the requested groups and tools."""
        monkeypatch.setenv("MAHAVISHNU_TOOL_PROFILE", profile)
        mcp = FastMCP(name=f"eval-profile-{profile}")
        requested: list[str] = []

        def _make(name: str) -> Any:
            def _register(server: FastMCP) -> None:
                requested.append(name)
                if name == "_register_eval_tools":
                    register_eval_tools(server)

            return _register

        group_names = {
            name for group in PROFILE_REGISTRATIONS.values() for name in group
        } | set(MAHAVISHNU_MANDATORY_GROUPS)
        await _apply_tool_profile(
            mcp,
            profile_env_var="MAHAVISHNU_TOOL_PROFILE",
            registrations=PROFILE_REGISTRATIONS,  # ty: ignore[invalid-argument-type]
            registration_map={name: _make(name) for name in group_names},
            register_all_fn=None,
            mandatory_groups=MAHAVISHNU_MANDATORY_GROUPS,
            yaml_loader=settings_yaml_loader,
        )
        tool_names = {tool.name for tool in await mcp.list_tools()}
        return set(requested), tool_names

    minimal_groups, minimal_tools = await _run_profile("minimal")
    assert "_register_eval_tools" not in minimal_groups
    assert not minimal_tools & EVAL_TOOL_NAMES

    standard_groups, standard_tools = await _run_profile("standard")
    assert "_register_eval_tools" in standard_groups
    assert standard_tools >= EVAL_TOOL_NAMES


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-005"])
async def test_e4_run_suite_needs_no_eval_pool(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The tool runs a suite without an EvalPool being constructed."""
    from mahavishnu.pools.eval_pool import EvalPool

    _install_settings(monkeypatch, _eval_settings(tmp_path))

    def _explode(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("the eval tools must not construct an EvalPool")

    monkeypatch.setattr(EvalPool, "__init__", _explode)

    mcp = FastMCP(name="eval-no-pool")
    register_eval_tools(mcp)

    dataset = _dataset(tmp_path)
    result = await _call(
        mcp,
        "eval_run_suite",
        {"suite": str(dataset), "model": "mahavishnu.mock"},
    )
    assert result["status"] == "completed"


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-005"])
async def test_run_suite_reports_a_missing_dataset_as_an_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A dataset that cannot be loaded produces an error, not a raise."""
    _install_settings(monkeypatch, _eval_settings(tmp_path))

    mcp = FastMCP(name="eval-missing-dataset")
    register_eval_tools(mcp)

    result = await _call(
        mcp,
        "eval_run_suite",
        {"suite": str(tmp_path / "nope.jsonl"), "model": "mahavishnu.mock"},
    )
    assert result["status"] == "error"
    assert result["error_type"] == "EvalDatasetLoadError"


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-005"])
async def test_get_run_reports_an_unknown_run_as_an_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An unknown run id produces an error, not a raise."""
    _install_settings(monkeypatch, _eval_settings(tmp_path))

    mcp = FastMCP(name="eval-unknown-run")
    register_eval_tools(mcp)

    result = await _call(mcp, "eval_get_run", {"run_id": "does-not-exist"})
    assert result["status"] == "error"
    assert result["error_type"] == "EvalStorageError"


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-002"])
async def test_a_dataset_outside_the_root_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A dataset outside the configured root is refused.

    The MCP surface is server-reachable: without confinement a client
    could name any file on disk and have the server read it.
    """
    _install_settings(monkeypatch, _eval_settings(tmp_path))

    outside = tmp_path.parent / "outside-dataset.jsonl"
    outside.write_text(
        '{"id": "c1", "input": "x", "expected": "x"}\n', encoding="utf-8"
    )

    mcp = FastMCP(name="eval-confinement")
    register_eval_tools(mcp)

    result = await _call(
        mcp,
        "eval_register_dataset",
        {"path": str(outside)},
    )
    assert result["status"] == "error"
    assert result["error_type"] == "EvalDatasetLoadError"
    assert "outside the eval dataset root" in result["error"]


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-003"])
async def test_a_caller_cannot_raise_the_operators_budget(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A caller-supplied budget is clamped to the operator's cap.

    The operator's budget is a ceiling. A client that names a larger one
    is asking to spend money the operator did not authorise.

    The assertion is on the budget the engine is actually handed, not
    on the clamp helper: the tool builds the suite, and the suite's
    cap is what the run is held to. Asserting the helper would still
    pass if the tool stopped calling it.

    (The suite the tool builds prices the model at zero, so the run
    itself costs nothing and the *spend* cannot show the clamp. The
    budget the engine receives is where the clamp is visible.)
    """
    from mahavishnu.core.eval.engine import EvalEngine

    captured: list[EvalSuite] = []

    class _CapturingEngine(EvalEngine):
        """An engine that remembers the suite it was asked to run."""

        async def run_suite(self, suite: EvalSuite) -> EvalRunResult:
            captured.append(suite)
            return await super().run_suite(suite)

    monkeypatch.setattr("mahavishnu.core.eval.engine.EvalEngine", _CapturingEngine)
    _install_settings(monkeypatch, _eval_settings(tmp_path))

    mcp = FastMCP(name="eval-budget-clamp")
    register_eval_tools(mcp)

    dataset = _dataset(tmp_path)
    result = await _call(
        mcp,
        "eval_run_suite",
        {
            "suite": str(dataset),
            "model": "mahavishnu.mock",
            "params": {"budget_usd": 10_000.0},
        },
    )
    assert result["status"] == "completed"
    assert len(captured) == 1
    # The caller asked for 10,000; the operator allows 5.
    assert captured[0].cost_budget.max_usd == 5.0


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-003"])
async def test_a_caller_cannot_raise_the_token_ceiling(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A caller-supplied token ceiling is clamped, not honoured.

    The assertion is the *effect*: the run persists the model config
    it ran with, and the persisted ceiling is the operator's, not the
    caller's. Asserting the private clamp helper instead would still
    pass if the tool stopped calling it.
    """
    from mahavishnu.core.eval.settings import EvalSettings
    from mahavishnu.core.eval.storage_backends.sqlite import SqliteEvalStorage

    settings = EvalSettings(
        enabled=True,
        db_path=str(tmp_path / "runs.sqlite"),
        dataset_root=str(tmp_path),
        default_model_backend="mahavishnu.mock",
        default_scorers=["mahavishnu.exact_match"],
        max_tokens_per_call=512,
    )
    _install_settings(monkeypatch, settings)

    mcp = FastMCP(name="eval-token-clamp")
    register_eval_tools(mcp)

    dataset = _dataset(tmp_path)
    result = await _call(
        mcp,
        "eval_run_suite",
        {
            "suite": str(dataset),
            "model": "mahavishnu.mock",
            "params": {"max_tokens": 1_000_000},
        },
    )
    assert result["status"] == "completed"

    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    details = await storage.get_run(result["run_id"])
    assert details is not None
    model_config = details.run.model_configs["mahavishnu.mock"]
    assert model_config["max_tokens"] == 512


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-005"])
async def test_an_unknown_model_backend_names_the_alternatives(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A model name where a backend name belongs is a client error.

    The likeliest mistake is naming a model (``DeepSeek-Flash``) where a
    backend (``mahavishnu.mock``) is wanted. That must read as a
    client error with the available names, not as a server fault.
    """
    _install_settings(monkeypatch, _eval_settings(tmp_path))

    mcp = FastMCP(name="eval-unknown-backend")
    register_eval_tools(mcp)

    dataset = _dataset(tmp_path)
    result = await _call(
        mcp,
        "eval_run_suite",
        {"suite": str(dataset), "model": "DeepSeek-Flash"},
    )
    assert result["status"] == "error"
    assert result["error_type"] == "EvalEngineError"
    assert "unknown model backend 'DeepSeek-Flash'" in result["error"]
    assert "mahavishnu.mock" in result["error"]


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-003"])
async def test_an_unpriced_paid_backend_is_refused_by_the_tool(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The paid backend cannot run uncapped through the MCP tool."""
    monkeypatch.setenv("MINIMAX_API_KEY", "test-key")
    _install_settings(monkeypatch, _eval_settings(tmp_path))
    mcp = FastMCP(name="eval-unpriced")
    register_eval_tools(mcp)
    dataset = _dataset(tmp_path)

    result = await _call(
        mcp,
        "eval_run_suite",
        {"suite": str(dataset), "model": "mahavishnu.openai_compatible"},
    )
    assert result["status"] == "error"
    assert result["error_type"] == "EvalEngineError"
    assert "no token price" in result["error"]


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-002"])
async def test_a_llm_judge_scorer_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The unpublished judge scorer is a client error, not a per-case failure."""
    _install_settings(monkeypatch, _eval_settings(tmp_path))
    mcp = FastMCP(name="eval-judge")
    register_eval_tools(mcp)
    dataset = _dataset(tmp_path)

    result = await _call(
        mcp,
        "eval_run_suite",
        {
            "suite": str(dataset),
            "model": "mahavishnu.mock",
            "params": {"scorers": ["mahavishnu.llm_judge"]},
        },
    )

    assert result["status"] == "error"
    assert result["error_type"] == "EvalScoringError"
    assert "not available" in result["error"]


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-003"])
async def test_a_zero_token_ceiling_is_floored_to_a_positive_limit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """params={'max_tokens': 0} runs with the smallest legal ceiling."""
    from mahavishnu.core.eval.storage_backends.sqlite import SqliteEvalStorage

    _install_settings(monkeypatch, _eval_settings(tmp_path))
    mcp = FastMCP(name="eval-zero-tokens")
    register_eval_tools(mcp)
    dataset = _dataset(tmp_path)

    result = await _call(
        mcp,
        "eval_run_suite",
        {
            "suite": str(dataset),
            "model": "mahavishnu.mock",
            "params": {"max_tokens": 0},
        },
    )
    assert result["status"] == "completed"

    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    details = await storage.get_run(result["run_id"])
    assert details is not None
    assert details.run.model_configs["mahavishnu.mock"]["max_tokens"] == 1


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-009"])
async def test_params_opt_into_a_report_evaluator(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """params['report_evaluators'] reaches the written report's Analyses."""
    _install_settings(monkeypatch, _eval_settings(tmp_path))
    mcp = FastMCP(name="eval-report-evaluator")
    register_eval_tools(mcp)
    dataset = _dataset(tmp_path)

    ran = await _call(
        mcp,
        "eval_run_suite",
        {
            "suite": str(dataset),
            "model": "mahavishnu.mock",
            "params": {"report_evaluators": ["mahavishnu.confusion_matrix"]},
        },
    )

    assert ran["status"] == "completed"
    report_path = tmp_path / "reports" / ran["report_path"]
    document = report_path.read_text(encoding="utf-8")
    assert "## Analyses" in document
    assert "### Confusion Matrix" in document


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-005"])
async def test_an_unknown_report_evaluator_is_a_client_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An unknown report-evaluator name returns an error dict with the options."""
    _install_settings(monkeypatch, _eval_settings(tmp_path))
    mcp = FastMCP(name="eval-unknown-report-evaluator")
    register_eval_tools(mcp)
    dataset = _dataset(tmp_path)

    result = await _call(
        mcp,
        "eval_run_suite",
        {
            "suite": str(dataset),
            "model": "mahavishnu.mock",
            "params": {"report_evaluators": ["nope"]},
        },
    )

    assert result["status"] == "error"
    assert result["error_type"] == "EvalEngineError"
    assert "unknown report evaluator" in result["error"]


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-005"])
async def test_scorers_accept_a_comma_separated_string(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A string params['scorers'] is split into names, not characters."""
    _install_settings(monkeypatch, _eval_settings(tmp_path))
    mcp = FastMCP(name="eval-string-scorers")
    register_eval_tools(mcp)
    dataset = _dataset(tmp_path)

    result = await _call(
        mcp,
        "eval_run_suite",
        {
            "suite": str(dataset),
            "model": "mahavishnu.mock",
            "params": {"scorers": "mahavishnu.exact_match"},
        },
    )

    assert result["status"] == "completed"
    assert result["summary"]["scored_cases"] == 2


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-005"])
async def test_a_bad_eval_config_returns_an_error_dict(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A settings failure inside a tool body returns an error dict, not a raise."""
    _install_settings(monkeypatch, _eval_settings(tmp_path))
    mcp = FastMCP(name="eval-bad-config")
    register_eval_tools(mcp)

    def _broken_settings() -> EvalSettings:
        raise RuntimeError("eval settings are broken")

    monkeypatch.setattr(
        "mahavishnu.core.eval.settings.get_eval_settings",
        _broken_settings,
    )

    result = await _call(mcp, "eval_get_run", {"run_id": "anything"})
    assert result["status"] == "error"
    assert result["error_type"] == "RuntimeError"


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-005"])
async def test_guarded_logs_no_raw_credentials(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Guarded failures log the classified error and a redacted traceback."""
    from mahavishnu.core.errors import EvalEngineError
    from mahavishnu.mcp.tools.eval_tools import _guarded

    secret = "sk-live-ABCDEFGHIJKLMNOPQRSTUVWX"

    async def _fail() -> dict[str, Any]:
        raise EvalEngineError(
            "the eval run failed", details={"run_id": "run-1"}
        ) from RuntimeError(f"provider said api_key={secret}")

    with caplog.at_level(logging.DEBUG, logger="mahavishnu.mcp.tools.eval_tools"):
        result = await _guarded(_fail, action_name="run_suite")

    assert result["status"] == "error"
    assert result["error_type"] == "EvalEngineError"
    assert secret not in caplog.text


@pytest.mark.integration
@pytest.mark.req(["REQ-EVAL-003"])
async def test_the_clamp_helper_survives_hostile_input() -> None:
    """The clamp helper is total: a hostile value cannot raise or pass through.

    The helper is the last thing between a caller's number and the
    engine's budget, so it has to answer for every input. A NaN, a
    string, and a value below the floor all resolve to a number the
    engine can hold.
    """
    from mahavishnu.mcp.tools.eval_tools import _clamped

    assert _clamped(64, 512) == 64
    assert _clamped(float("nan"), 512) == 512
    assert _clamped("nonsense", 512) == 512
    assert _clamped(-10, 512) == 0.0
    assert _clamped(10_000, 512) == 512
