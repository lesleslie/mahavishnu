"""Tests for the B5 review sweep-list measurement automation."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scripts import measure_review_sweep_list as b5


def _record(tmp_path, *, commit: str = "branchsha") -> Any:
    path = tmp_path / "measurement.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "repo": "/repo",
                "branch": "feat/x",
                "base_ref": "main",
                "base": "basesha",
                "commit": commit,
                "rounds_required": 3,
                "arms": {
                    "without": {
                        "commit": "withoutsha",
                        "worktree": "/tmp/without",
                        "rounds": {},
                    },
                    "with": {
                        "commit": "withsha",
                        "worktree": "/tmp/with",
                        "rounds": {},
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def _state(arm: str, round_number: int, **sweep_overrides: Any) -> dict[str, Any]:
    sweep = None
    if arm == "with":
        sweep = {
            "anchor_commit": "branchsha",
            "created_at": "2026-12-27T00:00:00Z",
            "covered_files": ["a.py"],
            "total_files": 1,
            "findings": 0,
        }
        sweep.update(sweep_overrides)
    return {
        "reviewers_invoked": [{"agent": "python-pro"}],
        "review_summary": {"round": round_number},
        "open_findings": [],
        "sweep_list": sweep,
    }


def _log(cost: float = 0.25, *, extra: str = "") -> str:
    return (
        f"{b5.COST_HEADER}\n"
        f"  python-pro: duration_ms=1200 num_turns=3 "
        f'total_cost_usd={cost} usage={{"input_tokens": 10, "output_tokens": 5}}\n'
        f"{extra}"
    )


def _write_round(
    tmp_path,
    *,
    arm: str,
    round_number: int,
    cost: float = 0.25,
    **sweep_overrides: Any,
) -> tuple[Any, Any]:
    log = tmp_path / f"{arm}-{round_number}.log"
    log.write_text(_log(cost), encoding="utf-8")
    state = tmp_path / f"{arm}-{round_number}.state.json"
    state.write_text(
        json.dumps(_state(arm, round_number, **sweep_overrides)),
        encoding="utf-8",
    )
    return log, state


def _collect_round(
    tmp_path,
    record_path,
    *,
    arm: str,
    round_number: int,
    cost: float,
    **sweep_overrides: Any,
) -> dict[str, Any]:
    log, state = _write_round(
        tmp_path,
        arm=arm,
        round_number=round_number,
        cost=cost,
        **sweep_overrides,
    )
    return b5.collect_round(record_path, arm, round_number, log, state)


def _collect_all(tmp_path, record_path) -> None:
    for arm, costs in (
        ("without", [0.3, 0.4, 0.5]),
        ("with", [0.1, 0.2, 0.3]),
    ):
        for round_number, cost in enumerate(costs, 1):
            _collect_round(
                tmp_path,
                record_path,
                arm=arm,
                round_number=round_number,
                cost=cost,
            )


def test_parse_cost_block_retains_unmeasured_and_in_flight() -> None:
    text = (
        f"{b5.COST_HEADER}\n"
        "  python-pro: duration_ms=100 num_turns=2 total_cost_usd=0.25 "
        'usage={"input_tokens": 10}\n'
        "  qa: in flight when the round settled; cancelled, spend unmeasured "
        "and not included\n"
        "  unmeasured: duration_ms=- num_turns=- total_cost_usd=- usage=-\n"
    )

    entries = b5.parse_cost_block(text)

    assert entries[0]["agent"] == "python-pro"
    assert entries[0]["usage"] == {"input_tokens": 10}
    assert entries[1]["status"] == "in_flight"
    assert entries[2]["status"] == "unmeasured"
    assert entries[2]["total_cost_usd"] is None


def test_parse_cost_block_returns_empty_without_header() -> None:
    assert b5.parse_cost_block("no cost block here\n") == []


def test_parse_sweep_lines() -> None:
    lines = "review sweep list fresh: anchor=abc123 age=12s\nother\n"

    assert b5.parse_sweep_lines(lines) == [{"anchor": "abc123", "age_s": 12}]


def test_collect_round_stores_structured_costs_and_anchor(tmp_path) -> None:
    record_path = _record(tmp_path)

    round_record = _collect_round(
        tmp_path,
        record_path,
        arm="with",
        round_number=1,
        cost=0.25,
    )

    assert round_record["reviewers"][0]["agent"] == "python-pro"
    assert round_record["reviewers"][0]["total_cost_usd"] == 0.25
    saved = json.loads(record_path.read_text(encoding="utf-8"))
    assert saved["arms"]["with"]["rounds"]["1"]["sweep_list"]["anchor_commit"] == (
        "branchsha"
    )


def test_collect_round_rejects_anchor_mismatch_and_non_reuse(tmp_path) -> None:
    record_path = _record(tmp_path)
    log, state = _write_round(
        tmp_path,
        arm="with",
        round_number=1,
        anchor_commit="wrong",
    )
    with pytest.raises(b5.MeasurementError, match="anchor"):
        b5.collect_round(record_path, "with", 1, log, state)

    _collect_round(tmp_path, record_path, arm="with", round_number=1, cost=0.2)
    log2, state2 = _write_round(
        tmp_path,
        arm="with",
        round_number=2,
        created_at="2026-12-28T00:00:00Z",
    )
    with pytest.raises(b5.MeasurementError, match="not reused"):
        b5.collect_round(record_path, "with", 2, log2, state2)

    log3, state3 = _write_round(tmp_path, arm="with", round_number=3)
    with pytest.raises(b5.MeasurementError, match="sequentially"):
        b5.collect_round(record_path, "with", 3, log3, state3)


def test_collect_round_treats_missing_findings_as_empty_list(tmp_path) -> None:
    record_path = _record(tmp_path)
    log = tmp_path / "with-1.log"
    log.write_text(_log(), encoding="utf-8")
    state = _state("with", 1)
    del state["sweep_list"]["findings"]
    state_path = tmp_path / "with-1.state.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")

    round_one = b5.collect_round(record_path, "with", 1, log, state_path)

    assert "findings" not in round_one["sweep_list"]

    for round_number in (2, 3):
        log_n, state_n = _write_round(tmp_path, arm="with", round_number=round_number)
        state_json = json.loads(state_n.read_text(encoding="utf-8"))
        del state_json["sweep_list"]["findings"]
        state_n.write_text(json.dumps(state_json), encoding="utf-8")
        b5.collect_round(record_path, "with", round_number, log_n, state_n)

    for round_number, cost in enumerate((0.3, 0.4, 0.5), 1):
        _collect_round(
            tmp_path,
            record_path,
            arm="without",
            round_number=round_number,
            cost=cost,
        )

    report = b5.build_report(json.loads(record_path.read_text(encoding="utf-8")))

    assert report["checks"]["sweep_anchor_checks"] is True
    assert report["complete"] is True


def test_collect_round_rejects_sweep_in_without_arm(tmp_path) -> None:
    record_path = _record(tmp_path)
    log = tmp_path / "log"
    log.write_text(_log(), encoding="utf-8")
    state = tmp_path / "state.json"
    state.write_text(json.dumps(_state("with", 1)), encoding="utf-8")

    with pytest.raises(b5.MeasurementError, match="without-list"):
        b5.collect_round(record_path, "without", 1, log, state)


def test_collect_round_requires_reviewer_capture(tmp_path) -> None:
    record_path = _record(tmp_path)
    log = tmp_path / "log"
    log.write_text("nothing captured\n", encoding="utf-8")
    state = tmp_path / "state.json"
    state.write_text(
        json.dumps({"reviewers_invoked": [], "sweep_list": None}),
        encoding="utf-8",
    )

    with pytest.raises(b5.MeasurementError, match="no reviewer capture"):
        b5.collect_round(record_path, "without", 1, log, state)


def test_collect_round_rejects_duplicate_round(tmp_path) -> None:
    record_path = _record(tmp_path)
    _collect_round(tmp_path, record_path, arm="with", round_number=1, cost=0.2)
    log, state = _write_round(tmp_path, arm="with", round_number=1)

    with pytest.raises(b5.MeasurementError, match="already collected"):
        b5.collect_round(record_path, "with", 1, log, state)


def test_build_report_incomplete_refuses_verdict(tmp_path) -> None:
    record = json.loads(_record(tmp_path).read_text(encoding="utf-8"))

    report = b5.build_report(record)

    assert report["complete"] is False
    assert report["verdict"] == "incomplete"
    assert len(report["missing_rounds"]) == 6
    assert report["comparison"] == {}


def test_build_report_computes_paired_medians_and_comparison(tmp_path) -> None:
    record_path = _record(tmp_path)
    _collect_all(tmp_path, record_path)
    record = json.loads(record_path.read_text(encoding="utf-8"))

    report = b5.build_report(record)

    assert report["complete"] is True
    assert all(report["checks"].values())
    assert report["comparison"]["total_cost_usd"] == {
        "with_minus_without_median": pytest.approx(-0.2)
    }
    markdown = b5.render_markdown(report)
    assert "## Reviewer records" in markdown
    assert "| with | 1 | python-pro | measured |" in markdown
    assert "## Median delta (with - without)" in markdown


def test_prepare_measurement_creates_record_and_worktrees(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    refs = {
        "feat/x": "branchsha",
        "388cce18a": "withoutsha",
        "main": "withsha",
        "69c5b16f1": "b5sha",
    }

    def fake_run(cmd: list[str], **_kwargs: Any) -> Any:
        args = cmd[3:]
        if args[0] == "rev-parse":
            ref = args[2].removesuffix("^{commit}")
            return SimpleNamespace(returncode=0, stdout=f"{refs[ref]}\n", stderr="")
        if args[0] == "merge-base":
            stdout = "" if "--is-ancestor" in args else "basesha\n"
            return SimpleNamespace(returncode=0, stdout=stdout, stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(b5.subprocess, "run", fake_run)
    repo = tmp_path / "repo"
    repo.mkdir()
    record_path = tmp_path / "measurement.json"
    worktrees = tmp_path / "worktrees"

    record = b5.prepare_measurement(
        repo,
        "feat/x",
        record_path,
        without_ref="388cce18a",
        with_ref="main",
        worktrees_dir=worktrees,
        b5_ref="69c5b16f1",
    )

    assert record["commit"] == "branchsha"
    assert record["base"] == "basesha"
    assert record["arms"]["without"]["commit"] == "withoutsha"
    assert record["arms"]["with"]["commit"] == "withsha"
    saved = json.loads(record_path.read_text(encoding="utf-8"))
    assert Path(saved["arms"]["without"]["worktree"]).name == "without"
    assert Path(saved["arms"]["with"]["worktree"]).name == "with"
    assert worktrees.is_dir()


def test_prepare_measurement_rejects_worktree_inside_repo(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    refs = {
        "feat/x": "branchsha",
        "388cce18a": "withoutsha",
        "main": "withsha",
        "69c5b16f1": "b5sha",
    }

    def fake_run(cmd: list[str], **_kwargs: Any) -> Any:
        args = cmd[3:]
        if args[0] == "rev-parse":
            ref = args[2].removesuffix("^{commit}")
            return SimpleNamespace(returncode=0, stdout=f"{refs[ref]}\n", stderr="")
        if args[0] == "merge-base":
            stdout = "" if "--is-ancestor" in args else "basesha\n"
            return SimpleNamespace(returncode=0, stdout=stdout, stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(b5.subprocess, "run", fake_run)
    repo = tmp_path / "repo"
    repo.mkdir()

    with pytest.raises(b5.MeasurementError, match="outside the repository"):
        b5.prepare_measurement(
            repo,
            "feat/x",
            tmp_path / "measurement.json",
            with_ref="main",
            worktrees_dir=repo / "wt",
            b5_ref="69c5b16f1",
        )


def test_main_report_returns_nonzero_when_incomplete(
    tmp_path, capsys: pytest.CaptureFixture[str]
) -> None:
    record_path = _record(tmp_path)

    code = b5.main(["report", "--record", str(record_path)])

    assert code == 1
    assert "incomplete" in capsys.readouterr().out
