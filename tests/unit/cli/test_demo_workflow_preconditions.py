"""Precondition checks for the 3 workflow demos (PR #3).

The demos' preconditions functions are the CLI-friendly surface for
"is this composition even runnable from my shell?" — empty list = pass,
non-empty list = human-readable failures. Each function accepts
injectable probes (env getters, HTTP probes, ``shutil.which``
substitutes) so the tests can drive every branch without touching the
real substrate.
"""

from __future__ import annotations

import pytest

# ---------------------------------------------------------------------------
# workflow-pool-worker-terminal
# ---------------------------------------------------------------------------


def test_workflow_pool_worker_terminal_preconditions_pass_with_mock() -> None:
    from mahavishnu.cli.demo_cli import (
        _check_workflow_pool_worker_terminal_preconditions,
    )

    failures = _check_workflow_pool_worker_terminal_preconditions(
        adapter="mock",
        exists=lambda _: True,  # bypass Shepherd workspace probe
    )
    assert failures == []


def test_workflow_pool_worker_terminal_preconditions_pass_with_tmux_when_present() -> (
    None
):
    from mahavishnu.cli.demo_cli import (
        _check_workflow_pool_worker_terminal_preconditions,
    )

    failures = _check_workflow_pool_worker_terminal_preconditions(
        adapter="tmux",
        tmux_which=lambda _: "/usr/bin/tmux",
        exists=lambda _: True,
    )
    assert failures == []


def test_workflow_pool_worker_terminal_preconditions_fail_when_tmux_missing() -> None:
    from mahavishnu.cli.demo_cli import (
        _check_workflow_pool_worker_terminal_preconditions,
    )

    failures = _check_workflow_pool_worker_terminal_preconditions(
        adapter="tmux",
        tmux_which=lambda _: None,
        exists=lambda _: True,
    )
    assert any("tmux" in f for f in failures)


def test_workflow_pool_worker_terminal_preconditions_fail_when_adapter_unsupported() -> (
    None
):
    from mahavishnu.cli.demo_cli import (
        _check_workflow_pool_worker_terminal_preconditions,
    )

    failures = _check_workflow_pool_worker_terminal_preconditions(
        adapter="crow",
        exists=lambda _: True,
    )
    assert any("unsupported" in f for f in failures)


def test_workflow_pool_worker_terminal_preconditions_fail_when_shepherd_workspace_uninitialized() -> (
    None
):
    """Shepherd precondition fires when the workspace marker ``.vcscore`` is missing.

    The triple-composition demo uses ``MahavishnuPool`` (the only pool
    that wires a ``terminal_manager`` directly), so it inherits the
    Shepherd-workspace requirement — surfaced here so the operator
    sees a clear "run sp init first" message instead of an MHV-312
    stack trace at runtime.
    """
    from pathlib import Path

    from mahavishnu.cli.demo_cli import (
        _check_workflow_pool_worker_terminal_preconditions,
    )

    failures = _check_workflow_pool_worker_terminal_preconditions(
        adapter="mock",
        exists=lambda _: False,
        home=Path("/tmp/fake-home-for-shepherd-test"),
    )
    assert any("Shepherd workspace" in f and "sp init" in f for f in failures), (
        f"expected a Shepherd-init remediation message, got: {failures}"
    )


# ---------------------------------------------------------------------------
# workflow-multi-pool-handoff
# ---------------------------------------------------------------------------


def test_workflow_multi_pool_handoff_preconditions_pass_with_pi_pi() -> None:
    from mahavishnu.cli.demo_cli import _check_workflow_multi_pool_handoff_preconditions

    # pi requires npx; use injectable which + skip session-buddy probe
    failures = _check_workflow_multi_pool_handoff_preconditions(
        source_pool="pi",
        target_pool="pi",
        tmux_which=lambda _: None,
    )
    # No tmux check fires for source/target=pi; HTTP probe only fires
    # for source/target=session-buddy (default source is sb but we
    # overrode to pi above).
    assert failures == []


def test_workflow_multi_pool_handoff_preconditions_fail_when_source_pool_unsupported() -> (
    None
):
    from mahavishnu.cli.demo_cli import _check_workflow_multi_pool_handoff_preconditions

    failures = _check_workflow_multi_pool_handoff_preconditions(
        source_pool="runpod",
        target_pool="mahavishnu",
        tmux_which=lambda _: "/usr/bin/tmux",
    )
    assert any("not supported" in f for f in failures)


def test_workflow_multi_pool_handoff_preconditions_fail_when_target_pool_unsupported() -> (
    None
):
    from mahavishnu.cli.demo_cli import _check_workflow_multi_pool_handoff_preconditions

    failures = _check_workflow_multi_pool_handoff_preconditions(
        source_pool="mahavishnu",
        target_pool="runpod",
        tmux_which=lambda _: "/usr/bin/tmux",
    )
    assert any("not supported" in f for f in failures)


def test_workflow_multi_pool_handoff_preconditions_fail_when_mahavishnu_target_lacks_tmux() -> (
    None
):
    from mahavishnu.cli.demo_cli import _check_workflow_multi_pool_handoff_preconditions

    failures = _check_workflow_multi_pool_handoff_preconditions(
        source_pool="pi",
        target_pool="mahavishnu",
        tmux_which=lambda _: None,
    )
    assert any("tmux" in f for f in failures)


# ---------------------------------------------------------------------------
# workflow-terminal-adapter-swap
# ---------------------------------------------------------------------------


def test_workflow_adapter_swap_preconditions_pass_with_distinct_adapters() -> None:
    from mahavishnu.cli.demo_cli import (
        _check_workflow_terminal_adapter_swap_preconditions,
    )

    failures = _check_workflow_terminal_adapter_swap_preconditions(
        adapter_a="mock",
        adapter_b="tmux",
        tmux_which=lambda _: "/usr/bin/tmux",
        exists=lambda _: True,  # bypass both Shepherd workspace probes
    )
    assert failures == []


def test_workflow_adapter_swap_preconditions_pass_with_mock_mock_and_explicit_check() -> (
    None
):
    """Same-name adapters are rejected — exercise the rejection path explicitly."""
    from mahavishnu.cli.demo_cli import (
        _check_workflow_terminal_adapter_swap_preconditions,
    )

    # mock vs mock is rejected (swap is meaningless). The same-name
    # failure surfaces BEFORE the Shepherd check (it comes earlier in
    # the precondition function), so this test passes regardless of
    # the workspace state.
    failures = _check_workflow_terminal_adapter_swap_preconditions(
        adapter_a="mock",
        adapter_b="mock",
    )
    assert any("two different" in f for f in failures)


def test_workflow_adapter_swap_preconditions_fail_when_unsupported_adapter() -> None:
    from mahavishnu.cli.demo_cli import (
        _check_workflow_terminal_adapter_swap_preconditions,
    )

    failures = _check_workflow_terminal_adapter_swap_preconditions(
        adapter_a="crow",
        adapter_b="mock",
        exists=lambda _: True,
    )
    assert any("not supported" in f for f in failures)


def test_workflow_adapter_swap_preconditions_fail_when_tmux_missing() -> None:
    from mahavishnu.cli.demo_cli import (
        _check_workflow_terminal_adapter_swap_preconditions,
    )

    failures = _check_workflow_terminal_adapter_swap_preconditions(
        adapter_a="mock",
        adapter_b="tmux",
        tmux_which=lambda _: None,
        exists=lambda _: True,
    )
    assert any("tmux" in f for f in failures)


def test_workflow_adapter_swap_preconditions_fail_when_shepherd_workspace_uninitialized() -> (
    None
):
    """Both Shepherd workspace probes fire when the marker is missing.

    The swap demo runs the same task through two pools back-to-back
    (one per adapter). Each pool needs its own Shepherd workspace, so
    BOTH ``demo-aswap-adapter_a/workspace`` and
    ``demo-aswap-adapter_b/workspace`` are checked. When the
    ``.vcscore`` marker is reported missing, the precondition surfaces
    two remediation lines so the operator can ``sp init`` each.
    """

    from mahavishnu.cli.demo_cli import (
        _check_workflow_terminal_adapter_swap_preconditions,
    )

    failures = _check_workflow_terminal_adapter_swap_preconditions(
        adapter_a="mock",
        adapter_b="mock",  # use mock/mock so the same-name check is the
        #                          first failure; this test focuses on
        #                          whether the Shepherd probes fire after
        #                          it. Note: with mock/mock the swap
        #                          rejection surfaces first, so we test
        #                          the distinct-adapter case below for
        #                          both Shepherd probes.
        exists=lambda _: False,
    )
    # With mock/mock, the same-name failure is the only thing in the
    # list (Shepherd checks come after the same-name check in the
    # function but still run, so we expect BOTH failures).
    assert any("two different" in f for f in failures)
    assert any("Shepherd workspace" in f for f in failures), (
        f"expected at least one Shepherd-init remediation, got: {failures}"
    )


def test_workflow_adapter_swap_preconditions_surfaces_both_shepherd_failures() -> None:
    """With distinct adapters, the precondition surfaces BOTH Shepherd failures."""
    from pathlib import Path

    from mahavishnu.cli.demo_cli import (
        _check_workflow_terminal_adapter_swap_preconditions,
    )

    failures = _check_workflow_terminal_adapter_swap_preconditions(
        adapter_a="mock",
        adapter_b="tmux",
        tmux_which=lambda _: "/usr/bin/tmux",
        exists=lambda _: False,
        home=Path("/tmp/fake-home-for-shepherd-test"),
    )
    shepherd_failures = [f for f in failures if "Shepherd workspace" in f]
    assert len(shepherd_failures) == 2, (
        f"expected 2 Shepherd failures (one per pool), got: {failures}"
    )
    assert any("demo-aswap-adapter_a" in f for f in shepherd_failures)
    assert any("demo-aswap-adapter_b" in f for f in shepherd_failures)


# ---------------------------------------------------------------------------
# workflow-pi-cascade (PR #4)
# ---------------------------------------------------------------------------


def test_workflow_pi_cascade_preconditions_pass_with_npx_present() -> None:
    from mahavishnu.cli.demo_cli import _check_workflow_pi_cascade_preconditions

    failures = _check_workflow_pi_cascade_preconditions(
        npx_which=lambda _: "/usr/bin/npx"
    )
    assert failures == []


def test_workflow_pi_cascade_preconditions_fail_when_npx_missing() -> None:
    from mahavishnu.cli.demo_cli import _check_workflow_pi_cascade_preconditions

    failures = _check_workflow_pi_cascade_preconditions(npx_which=lambda _: None)
    assert any("npx" in f for f in failures)


# ---------------------------------------------------------------------------
# workflow-pi-then-local (PR #4) — needs BOTH npx (PiPool) AND Shepherd
# workspace (MahavishnuPool) to be present.
# ---------------------------------------------------------------------------


def test_workflow_pi_then_local_preconditions_pass_when_npx_and_shepherd_present() -> (
    None
):
    from mahavishnu.cli.demo_cli import _check_workflow_pi_then_local_preconditions

    failures = _check_workflow_pi_then_local_preconditions(
        npx_which=lambda _: "/usr/bin/npx",
        exists=lambda _: True,  # bypass Shepherd workspace probe
    )
    assert failures == []


def test_workflow_pi_then_local_preconditions_fail_when_npx_missing() -> None:
    from mahavishnu.cli.demo_cli import _check_workflow_pi_then_local_preconditions

    failures = _check_workflow_pi_then_local_preconditions(
        npx_which=lambda _: None,
        exists=lambda _: True,
    )
    assert any("npx" in f for f in failures)


def test_workflow_pi_then_local_preconditions_fail_when_shepherd_workspace_uninitialized() -> (
    None
):
    """Shepherd precondition fires for the LOCAL pool (PiPool doesn't use Shepherd)."""
    from pathlib import Path

    from mahavishnu.cli.demo_cli import _check_workflow_pi_then_local_preconditions

    failures = _check_workflow_pi_then_local_preconditions(
        npx_which=lambda _: "/usr/bin/npx",
        exists=lambda _: False,
        home=Path("/tmp/fake-home-for-shepherd-test"),
    )
    assert any("Shepherd workspace" in f and "sp init" in f for f in failures), (
        f"expected a Shepherd-init remediation, got: {failures}"
    )
    # The Shepherd failure references the LOCAL stage's pool name
    # (``seq-<stage>-<engine>``), not the pi stage's.
    assert any("seq-local-mahavishnu" in f for f in failures)


def test_workflow_pi_then_local_preconditions_fail_with_both_messages() -> None:
    """When both npx is missing AND Shepherd is uninitialized, both surface."""
    from pathlib import Path

    from mahavishnu.cli.demo_cli import _check_workflow_pi_then_local_preconditions

    failures = _check_workflow_pi_then_local_preconditions(
        npx_which=lambda _: None,
        exists=lambda _: False,
        home=Path("/tmp/fake-home-for-shepherd-test"),
    )
    assert any("npx" in f for f in failures)
    assert any("Shepherd" in f for f in failures)


# ---------------------------------------------------------------------------
# workflow-engine-and-worker (Phase 6) — engine leg + worker leg
# ---------------------------------------------------------------------------


def test_workflow_engine_and_worker_preconditions_pass_when_available(
    monkeypatch,
) -> None:
    from mahavishnu.cli import demo_cli

    monkeypatch.setattr(demo_cli, "_check_prefect_preconditions", lambda **kwargs: [])
    failures = demo_cli._check_workflow_engine_and_worker_preconditions(
        engine_adapter="prefect",
        worker_type="terminal-pax",
        which=lambda _: "/usr/bin/tool",
    )
    assert failures == []


def test_workflow_engine_and_worker_preconditions_fail_when_tmux_missing(
    monkeypatch,
) -> None:
    from mahavishnu.cli import demo_cli

    monkeypatch.setattr(demo_cli, "_check_prefect_preconditions", lambda **kwargs: [])
    failures = demo_cli._check_workflow_engine_and_worker_preconditions(
        engine_adapter="prefect",
        worker_type="terminal-pax",
        which=lambda name: None if name == "tmux" else "/usr/bin/tool",
    )
    assert any("tmux" in failure for failure in failures)


def test_workflow_engine_and_worker_preconditions_fail_when_worker_binary_missing(
    monkeypatch,
) -> None:
    from mahavishnu.cli import demo_cli

    monkeypatch.setattr(demo_cli, "_check_prefect_preconditions", lambda **kwargs: [])
    failures = demo_cli._check_workflow_engine_and_worker_preconditions(
        engine_adapter="prefect",
        worker_type="terminal-pax",
        which=lambda name: None if name == "pydantic-ai-pax" else "/usr/bin/tool",
    )
    assert any("pydantic-ai-pax" in failure for failure in failures)


def test_workflow_engine_and_worker_preconditions_reject_unsupported_types() -> None:
    from mahavishnu.cli import demo_cli

    failures = demo_cli._check_workflow_engine_and_worker_preconditions(
        engine_adapter="agno",
        worker_type="terminal-crow",
        which=lambda _: "/usr/bin/tool",
    )
    assert any("worker_type" in failure for failure in failures)
    assert any("engine_adapter" in failure for failure in failures)


# ---------------------------------------------------------------------------
# terminal-pax / terminal-claude (Phase 8) — the harness demos skip cleanly
# when the CLI is missing, unauthenticated, or usage-limited
# ---------------------------------------------------------------------------


@pytest.mark.req(["REQ-C11"])
def test_terminal_pax_preconditions_pass_when_harness_ready(monkeypatch) -> None:
    from mahavishnu.cli import demo_cli

    monkeypatch.setattr(
        "mahavishnu.workers.pax_launch.require_pax_home", lambda: "/tmp/pax-home"
    )
    monkeypatch.setattr(
        "mahavishnu.workers.pax_launch.require_pax_database", lambda: "/tmp/pax.db"
    )
    failures = demo_cli._check_terminal_worker_preconditions(
        worker_type="terminal-pax",
        which=lambda _: "/usr/bin/tool",
        env_getter=lambda name: "key" if name == "MINIMAX_API_KEY" else None,
    )
    assert failures == []


def test_terminal_pax_preconditions_fail_when_binary_missing(monkeypatch) -> None:
    from mahavishnu.cli import demo_cli

    monkeypatch.setattr(
        "mahavishnu.workers.pax_launch.require_pax_home", lambda: "/tmp/pax-home"
    )
    monkeypatch.setattr(
        "mahavishnu.workers.pax_launch.require_pax_database", lambda: "/tmp/pax.db"
    )
    failures = demo_cli._check_terminal_worker_preconditions(
        worker_type="terminal-pax",
        which=lambda name: None if name == "pydantic-ai-pax" else "/usr/bin/tool",
        env_getter=lambda name: "key" if name == "MINIMAX_API_KEY" else None,
    )
    assert any("pydantic-ai-pax" in failure for failure in failures)


@pytest.mark.req(["REQ-C11"])
def test_terminal_pax_preconditions_fail_when_unauthenticated(monkeypatch) -> None:
    from mahavishnu.cli import demo_cli

    monkeypatch.setattr(
        "mahavishnu.workers.pax_launch.require_pax_home", lambda: "/tmp/pax-home"
    )
    monkeypatch.setattr(
        "mahavishnu.workers.pax_launch.require_pax_database", lambda: "/tmp/pax.db"
    )
    failures = demo_cli._check_terminal_worker_preconditions(
        worker_type="terminal-pax",
        which=lambda _: "/usr/bin/tool",
        env_getter=lambda _name: None,
    )
    assert any("MINIMAX_API_KEY" in failure for failure in failures)


def test_terminal_pax_preconditions_fail_when_profile_not_provisioned(
    monkeypatch,
) -> None:
    from mahavishnu.cli import demo_cli
    from mahavishnu.core.errors import ValidationError

    def missing_profile() -> str:
        raise ValidationError(
            "terminal-pax requires an existing absolute MAHAVISHNU_PAX_HOME"
        )

    monkeypatch.setattr(
        "mahavishnu.workers.pax_launch.require_pax_home", missing_profile
    )
    failures = demo_cli._check_terminal_worker_preconditions(
        worker_type="terminal-pax",
        which=lambda _: "/usr/bin/tool",
        env_getter=lambda name: "key" if name == "MINIMAX_API_KEY" else None,
    )
    assert any("Pax profile not ready" in failure for failure in failures)


def test_terminal_claude_preconditions_need_tmux_and_binary() -> None:
    from mahavishnu.cli import demo_cli

    failures = demo_cli._check_terminal_worker_preconditions(
        worker_type="terminal-claude",
        which=lambda name: None if name in {"tmux", "claude"} else "/usr/bin/tool",
        env_getter=lambda _name: None,
    )
    assert any("tmux" in failure for failure in failures)
    assert any("claude" in failure for failure in failures)


def test_terminal_worker_preconditions_reject_unknown_worker_type() -> None:
    from mahavishnu.cli import demo_cli

    failures = demo_cli._check_terminal_worker_preconditions(
        worker_type="terminal-qwen",
        which=lambda _: "/usr/bin/tool",
        env_getter=lambda _name: None,
    )
    assert any("not supported" in failure for failure in failures)


def test_terminal_demo_skip_reason_detects_usage_limit_and_auth() -> None:
    from mahavishnu.cli import demo_cli

    assert (
        demo_cli._terminal_demo_skip_reason(
            {"status": "failed", "error": "API usage limit reached"}
        )
        is not None
    )
    assert (
        demo_cli._terminal_demo_skip_reason(
            {"status": "failed", "error": "not authenticated"}
        )
        is not None
    )
    assert (
        demo_cli._terminal_demo_skip_reason(
            {"status": "completed", "answer_asserted": True}
        )
        is None
    )


def test_report_terminal_worker_result_skips_on_usage_limit(capsys) -> None:
    import pytest
    import typer

    from mahavishnu.cli import demo_cli

    result = {
        "status": "failed",
        "error": "usage limit exceeded",
        "answer_asserted": False,
        "contract_asserted": False,
    }
    with pytest.raises(typer.Exit) as excinfo:
        demo_cli._report_terminal_worker_result("Terminal-pax", result)
    assert excinfo.value.exit_code == 1
    err = capsys.readouterr().err
    assert "Precondition failure(s):" in err
    assert "skipped" in err


def test_report_terminal_worker_result_fails_on_answer_mismatch(capsys) -> None:
    import pytest
    import typer

    from mahavishnu.cli import demo_cli

    result = {
        "status": "completed",
        "answer_asserted": False,
        "contract_asserted": True,
        "answer": "something else",
    }
    with pytest.raises(typer.Exit) as excinfo:
        demo_cli._report_terminal_worker_result("Terminal-pax", result)
    assert excinfo.value.exit_code == 1
    assert "answer assertion failed" in capsys.readouterr().err
