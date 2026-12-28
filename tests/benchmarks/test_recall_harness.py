"""Unit tests for the recall benchmark harness (REQ-FLEETMEM-001)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from mahavishnu.benchmarks.recall import datasets, metrics, run, scoring, surfaces
from mahavishnu.benchmarks.recall.feed import FEED_STATE_PATH_ENV

# req: REQ-FLEETMEM-001


@pytest.fixture(autouse=True)
def _isolate_recall_feed_state(tmp_path: Any, monkeypatch: Any) -> None:
    """Keep publish tests off the real state directory."""
    monkeypatch.setenv(FEED_STATE_PATH_ENV, str(tmp_path / "recall_feed_state.json"))


def _question_line(qid: str = "q1", expected: str = "exp") -> str:
    """Return one valid dataset line."""
    return (
        f'{{"id": "{qid}", "query": "what happened", "expected_ids": ["{expected}"]}}'
    )


def _longmemeval_item(
    qid: str = "q1", expected: list[str] | None = None
) -> dict[str, Any]:
    """Return one LongMemEval question object."""
    return {
        "question_id": qid,
        "question": "what happened",
        "answer_session_ids": ["answer_s1"] if expected is None else expected,
    }


# ---------------------------------------------------------------------------
# datasets
# ---------------------------------------------------------------------------


def test_load_dataset_reads_questions(tmp_path: Any) -> None:
    """A valid JSONL file loads one question per line."""
    path = tmp_path / "toy.jsonl"
    path.write_text(
        _question_line() + "\n\n" + _question_line("q2", "exp2"), encoding="utf-8"
    )

    questions = datasets.load_dataset(path)

    assert [q.id for q in questions] == ["q1", "q2"]
    assert questions[0].expected_ids == ["exp"]


def test_load_dataset_missing_file_raises(tmp_path: Any) -> None:
    """A missing dataset is a dataset_fetch_failed error, not an empty list."""
    with pytest.raises(datasets.RecallDatasetLoadError) as excinfo:
        datasets.load_dataset(tmp_path / "absent.jsonl")

    assert "dataset_fetch_failed" in str(excinfo.value)
    assert excinfo.value.path == tmp_path / "absent.jsonl"


def test_load_dataset_names_the_bad_line(tmp_path: Any) -> None:
    """A malformed line reports its line number."""
    path = tmp_path / "toy.jsonl"
    path.write_text(_question_line() + "\n{not json}\n", encoding="utf-8")

    with pytest.raises(datasets.RecallDatasetLoadError) as excinfo:
        datasets.load_dataset(path)

    assert excinfo.value.line == 2


def test_load_dataset_rejects_invalid_question(tmp_path: Any) -> None:
    """A question without expected_ids is refused."""
    path = tmp_path / "toy.jsonl"
    path.write_text(
        '{"id": "q1", "query": "q", "expected_ids": []}\n', encoding="utf-8"
    )

    with pytest.raises(datasets.RecallDatasetLoadError):
        datasets.load_dataset(path)


def test_load_dataset_rejects_empty_file(tmp_path: Any) -> None:
    """A file with no questions is an error, not a zero-question benchmark."""
    path = tmp_path / "toy.jsonl"
    path.write_text("\n\n", encoding="utf-8")

    with pytest.raises(datasets.RecallDatasetLoadError):
        datasets.load_dataset(path)


def test_find_dataset_resolves_name_and_path(tmp_path: Any) -> None:
    """A bare name resolves under the dataset dir; a path is taken as given."""
    assert datasets.find_dataset("smoke", tmp_path) == tmp_path / "smoke.jsonl"
    explicit = tmp_path / "custom.jsonl"
    assert datasets.find_dataset(str(explicit), tmp_path) == explicit


def test_select_datasets_expands_all_and_dedupes(tmp_path: Any) -> None:
    """``all`` expands to every dataset and duplicates collapse."""
    (tmp_path / "a.jsonl").write_text(_question_line(), encoding="utf-8")
    (tmp_path / "b.jsonl").write_text(_question_line("q2", "exp2"), encoding="utf-8")

    selected = datasets.select_datasets(["all", "a"], tmp_path)

    assert [p.name for p in selected] == ["a.jsonl", "b.jsonl"]


def test_select_datasets_all_on_empty_dir_raises(tmp_path: Any) -> None:
    """``all`` over an empty directory fails loudly."""
    with pytest.raises(datasets.RecallDatasetLoadError):
        datasets.select_datasets(["all"], tmp_path)


def test_select_datasets_excludes_fixtures_from_all(tmp_path: Any) -> None:
    """The smoke fixture is never part of ``all``; naming it still selects it."""
    (tmp_path / "smoke.jsonl").write_text(_question_line(), encoding="utf-8")
    (tmp_path / "longmemeval.jsonl").write_text(
        _question_line("q2", "exp2"), encoding="utf-8"
    )

    assert [p.name for p in datasets.select_datasets(["all"], tmp_path)] == [
        "longmemeval.jsonl"
    ]
    assert [p.name for p in datasets.select_datasets(["smoke"], tmp_path)] == [
        "smoke.jsonl"
    ]


def test_select_datasets_all_with_only_fixtures_raises(tmp_path: Any) -> None:
    """A fixture-only directory has no labelled dataset to benchmark."""
    (tmp_path / "smoke.jsonl").write_text(_question_line(), encoding="utf-8")

    with pytest.raises(datasets.RecallDatasetLoadError, match="no labelled datasets"):
        datasets.select_datasets(["all"], tmp_path)


def test_load_dataset_reads_longmemeval_json(tmp_path: Any) -> None:
    """A raw LongMemEval question list loads into RecallQuestion rows."""
    path = tmp_path / "longmemeval.json"
    path.write_text(
        json.dumps(
            [
                _longmemeval_item(),
                _longmemeval_item("q2", ["answer_s2", "answer_s3"]),
            ]
        ),
        encoding="utf-8",
    )

    questions = datasets.load_dataset(path)

    assert [q.id for q in questions] == ["q1", "q2"]
    assert questions[0].query == "what happened"
    assert questions[1].expected_ids == ["answer_s2", "answer_s3"]


def test_longmemeval_question_without_answer_sessions_fails(tmp_path: Any) -> None:
    """An unlabelled LongMemEval question is a load error, not a scored row."""
    path = tmp_path / "longmemeval.json"
    path.write_text(json.dumps([_longmemeval_item(expected=[])]), encoding="utf-8")

    with pytest.raises(datasets.RecallDatasetLoadError, match="answer_session_ids"):
        datasets.load_dataset(path)


def test_load_dataset_reads_locomo_json(tmp_path: Any) -> None:
    """LoCoMo qa entries become RecallQuestions with dia_id evidence."""
    path = tmp_path / "locomo.json"
    payload = [
        {
            "sample_id": "conv-1",
            "qa": [
                {"question": "when?", "evidence": ["D1:3"], "category": 2},
                {"question": "unlabelled", "evidence": []},
                {"question": "where?", "evidence": ["D2:1", "D2:2"]},
            ],
        }
    ]
    path.write_text(json.dumps(payload), encoding="utf-8")

    questions = datasets.parse_locomo(payload, path=path)

    assert [q.id for q in questions] == ["conv-1:0", "conv-1:2"]
    assert questions[0].expected_ids == ["conv-1:D1:3"]
    assert questions[1].query == "where?"
    assert questions[1].expected_ids == ["conv-1:D2:1", "conv-1:D2:2"]
    assert datasets.load_dataset(path) == questions


def test_load_dataset_rejects_unsupported_json_shape(tmp_path: Any) -> None:
    """A JSON document that is neither LongMemEval nor LoCoMo fails loudly."""
    path = tmp_path / "other.json"
    path.write_text(json.dumps({"not": "a dataset"}), encoding="utf-8")

    with pytest.raises(
        datasets.RecallDatasetLoadError, match="unsupported JSON dataset shape"
    ):
        datasets.load_dataset(path)


def test_select_datasets_all_includes_raw_json(tmp_path: Any) -> None:
    """A raw .json dataset is labelled and is found by ``all``."""
    (tmp_path / "longmemeval.json").write_text(
        json.dumps([_longmemeval_item()]), encoding="utf-8"
    )
    (tmp_path / "smoke.jsonl").write_text(_question_line(), encoding="utf-8")

    assert [p.name for p in datasets.discover_datasets(tmp_path)] == [
        "longmemeval.json"
    ]
    assert [p.name for p in datasets.select_datasets(["all"], tmp_path)] == [
        "longmemeval.json"
    ]


def test_find_dataset_falls_back_to_raw_json(tmp_path: Any) -> None:
    """A bare name resolves to an existing .json when there is no .jsonl."""
    (tmp_path / "locomo.json").write_text("[]", encoding="utf-8")

    assert datasets.find_dataset("locomo", tmp_path) == tmp_path / "locomo.json"
    assert datasets.find_dataset("absent", tmp_path) == tmp_path / "absent.jsonl"


# ---------------------------------------------------------------------------
# scoring
# ---------------------------------------------------------------------------


def test_rank_of_first_match_returns_best_rank() -> None:
    """The best position among expected ids wins; absent ids are None."""
    assert scoring.rank_of_first_match(["a", "b"], ["x", "b", "a"]) == 2
    assert scoring.rank_of_first_match(["a"], ["x", "y"]) is None
    assert scoring.rank_of_first_match(["a"], ["a", "x", "a"]) == 1


def test_recall_at_k_counts_hits_within_k() -> None:
    """Recall is the hit fraction at the cutoff."""
    records = [
        {"expected_rank": 1},
        {"expected_rank": 7},
        {"expected_rank": None},
        {"expected_rank": 5},
    ]

    assert scoring.recall_at_k(records, 5) == 0.5
    assert scoring.recall_at_k(records, 10) == 0.75


def test_recall_at_k_rejects_empty_records() -> None:
    """An emptied result set fails the floor instead of scoring zero."""
    with pytest.raises(ValueError, match="zero records"):
        scoring.recall_at_k([], 5)


def test_recall_at_k_rejects_non_positive_k() -> None:
    """k must be at least 1."""
    with pytest.raises(ValueError, match="k must be >= 1"):
        scoring.recall_at_k([{"expected_rank": 1}], 0)


# ---------------------------------------------------------------------------
# surfaces
# ---------------------------------------------------------------------------


def test_parse_akosha_ids_skips_placeholder_rows() -> None:
    """Placeholder ids ('none') are not identities."""
    payload = {
        "results": [
            {"conversation_id": "none"},
            {"id": "m-1"},
            {"evidence_id": "m-2"},
        ]
    }

    assert surfaces.parse_akosha_ids(payload) == ["m-1", "m-2"]


def test_parse_session_buddy_ids_from_conversations() -> None:
    """Session-Buddy ids come from its conversations list."""
    payload = {"conversations": [{"conversation_id": "c1"}, {"id": "c2"}]}

    assert surfaces.parse_session_buddy_ids(payload) == ["c1", "c2"]


def test_parse_hybrid_search_ids_from_results() -> None:
    """Hybrid search ids come from its results list."""
    payload = {"results": [{"memory_id": "m1"}, {"id": "m2"}]}

    assert surfaces.parse_hybrid_search_ids(payload) == ["m1", "m2"]


def test_parse_hybrid_search_ids_prefers_metadata_corpus_id() -> None:
    """A document's UUID id yields to its canonical corpus id in metadata."""
    payload = {
        "results": [
            {"id": "uuid-1", "metadata": {"corpus_id": "answer_1"}},
            {"id": "uuid-2", "metadata": {}},
        ]
    }

    assert surfaces.parse_hybrid_search_ids(payload) == ["answer_1", "uuid-2"]


def test_parse_hybrid_search_ids_from_fastmcp_result_wrapper() -> None:
    """FastMCP wraps a list return value under ``result``."""
    payload = {"result": [{"id": "uuid-1", "metadata": {"corpus_id": "answer_1"}}]}

    assert surfaces.parse_hybrid_search_ids(payload) == ["answer_1"]


def test_parsers_reject_unparsable_payloads() -> None:
    """A markdown-only or unknown answer is an error, never a silent zero."""
    with pytest.raises(surfaces.SurfaceCallError, match="no ranked result list"):
        surfaces.parse_session_buddy_ids({"result": "no ids here"})
    with pytest.raises(surfaces.SurfaceCallError, match="no ranked result list"):
        surfaces.parse_akosha_ids("not a payload")


def test_parsers_accept_empty_result_lists() -> None:
    """A well-formed answer with zero hits is a genuine zero."""
    assert surfaces.parse_akosha_ids({"results": []}) == []
    assert surfaces.parse_hybrid_search_ids({"results": []}) == []


def test_select_surfaces_all_includes_structured_session_buddy() -> None:
    """Session-Buddy is scoreable now that it returns structured ids."""
    all_names = [s.name for s in surfaces.select_surfaces(["all"])]
    assert "session_buddy_search_conversations" in all_names
    assert "akosha_search_all_systems" in all_names
    assert (
        surfaces.SURFACES_BY_NAME["session_buddy_search_conversations"].pending is False
    )
    named = surfaces.select_surfaces(["session_buddy_search_conversations"])
    assert [s.name for s in named] == ["session_buddy_search_conversations"]
    with pytest.raises(ValueError, match="unknown surface"):
        surfaces.select_surfaces(["nope"])
    with pytest.raises(ValueError, match="unknown surface"):
        surfaces.select_surfaces(["all", "nope"])


def test_surface_url_uses_configured_endpoints() -> None:
    """Each surface reads its URL from settings, never a constant."""
    settings = SimpleNamespace(
        pools=SimpleNamespace(
            akosha_url="http://akosha.test/mcp",
            session_buddy_url="http://sb.test/mcp",
        ),
        agno=SimpleNamespace(
            tools=SimpleNamespace(mcp_server_url="http://mhv.test/mcp")
        ),
    )
    for surface in surfaces.SURFACES:
        assert surfaces.surface_url(surface, settings).startswith("http://")


def test_surface_url_rejects_unknown_server() -> None:
    """An unknown server name is a programming error."""
    bad = surfaces.Surface("bad", "nowhere", "tool", lambda p: [])
    with pytest.raises(ValueError, match="no URL configured"):
        surfaces.surface_url(bad, SimpleNamespace())


class _FakeClient:
    """Minimal MCP client double."""

    def __init__(self, payload: Any = None, *, error: Exception | None = None) -> None:
        self.payload = payload
        self.error = error
        self.closed = False
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.timeouts: list[float | None] = []

    async def call_tool(
        self,
        tool: str,
        arguments: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> Any:
        self.calls.append((tool, arguments))
        self.timeouts.append(timeout)
        if self.error is not None:
            raise self.error
        return self.payload

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_call_surface_returns_ids_and_closes() -> None:
    """A successful call parses ids and closes the client."""
    client = _FakeClient({"results": [{"id": "a"}, {"id": "b"}]})
    surface = surfaces.SURFACES_BY_NAME["akosha_search_all_systems"]
    settings = SimpleNamespace(
        pools=SimpleNamespace(akosha_url="http://akosha.test/mcp")
    )

    ids = await surfaces.call_surface(
        surface, "query", 10, settings=settings, client_factory=lambda **_: client
    )

    assert ids == ["a", "b"]
    assert client.calls == [
        ("akosha_search_all_systems", {"query": "query", "limit": 10})
    ]
    assert client.timeouts == [60.0]
    assert client.closed is True


@pytest.mark.asyncio
async def test_call_surface_wraps_errors() -> None:
    """A failing MCP call becomes a SurfaceCallError and still closes."""
    client = _FakeClient(error=RuntimeError("boom"))
    surface = surfaces.SURFACES_BY_NAME["mahavishnu_hybrid_search"]
    settings = SimpleNamespace(
        agno=SimpleNamespace(
            tools=SimpleNamespace(mcp_server_url="http://mhv.test/mcp")
        )
    )

    with pytest.raises(surfaces.SurfaceCallError, match="boom"):
        await surfaces.call_surface(
            surface, "query", 5, settings=settings, client_factory=lambda **_: client
        )
    assert client.closed is True


@pytest.mark.asyncio
async def test_call_surface_wraps_setup_errors() -> None:
    """A failure constructing the client is a surface error too."""
    surface = surfaces.SURFACES_BY_NAME["akosha_search_all_systems"]
    settings = SimpleNamespace(
        pools=SimpleNamespace(akosha_url="http://akosha.test/mcp")
    )

    def bad_factory(**kwargs: Any) -> Any:
        raise RuntimeError("cannot construct")

    with pytest.raises(surfaces.SurfaceCallError, match="cannot construct"):
        await surfaces.call_surface(
            surface, "query", 5, settings=settings, client_factory=bad_factory
        )


@pytest.mark.asyncio
async def test_call_surface_rejects_unparsable_answer() -> None:
    """A prose-only response is a surface error, not an empty result set."""
    client = _FakeClient({"result": "preview only, no ids"})
    surface = surfaces.SURFACES_BY_NAME["session_buddy_search_conversations"]
    settings = SimpleNamespace(
        pools=SimpleNamespace(session_buddy_url="http://sb.test/mcp")
    )

    with pytest.raises(surfaces.SurfaceCallError, match="no ranked result list"):
        await surfaces.call_surface(
            surface, "query", 5, settings=settings, client_factory=lambda **_: client
        )
    assert client.closed is True


# ---------------------------------------------------------------------------
# runner
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_surface_records_hits_misses_and_errors() -> None:
    """Each question yields one record; surface failures become misses."""
    questions = [
        datasets.RecallQuestion(id="q1", query="one", expected_ids=["a"]),
        datasets.RecallQuestion(id="q2", query="two", expected_ids=["b"]),
    ]
    surface = surfaces.SURFACES_BY_NAME["akosha_search_all_systems"]

    async def fake_call(surface: Any, query: str, limit: int) -> list[str]:
        if query == "two":
            raise surfaces.SurfaceCallError("down")
        return ["x", "a"]

    records = await run.run_surface(
        "toy", questions, surface, search_limit=10, call=fake_call
    )

    assert records[0]["expected_rank"] == 2
    assert records[0]["returned_ids"] == ["x", "a"]
    assert records[1]["expected_rank"] is None
    assert "down" in records[1]["error"]


def test_write_records_writes_per_question_jsonl(tmp_path: Any) -> None:
    """Records land under results/<dataset>/<surface>/<run_id>.jsonl."""
    path = run.write_records(
        [{"id": "q1"}], tmp_path, "toy", "akosha_search_all_systems", "r1"
    )

    assert path == tmp_path / "toy" / "akosha_search_all_systems" / "r1.jsonl"
    assert path.read_text(encoding="utf-8").strip() == '{"id": "q1"}'


def test_aggregate_returns_recall_per_k() -> None:
    """Aggregate computes R@k for every requested cutoff."""
    records = [{"expected_rank": 1}, {"expected_rank": 8}]

    assert run.aggregate(records, (5, 10)) == {5: 0.5, 10: 1.0}


def test_publish_writes_baseline_and_report(tmp_path: Any) -> None:
    """Publishing merges the run into baseline.json and renders RESULTS.md."""
    baseline = tmp_path / "baseline.json"
    report = tmp_path / "RESULTS.md"
    results = [
        {
            "dataset": "toy",
            "surface": "akosha_search_all_systems",
            "run_id": "r1",
            "recall_at_k": {5: 0.5, 10: 1.0},
        }
    ]

    run.publish(results, baseline_path=baseline, report_path=report)

    stored = json.loads(baseline.read_text(encoding="utf-8"))
    assert stored["datasets"]["toy"]["akosha_search_all_systems"]["recall_at_k"] == {
        "5": 0.5,
        "10": 1.0,
    }
    text = report.read_text(encoding="utf-8")
    assert "| toy | akosha_search_all_systems | 0.500 | 1.000 | r1 |" in text
    assert "## Gate" in text
    assert "pytest tests/benchmarks/test_recall_floor.py --no-cov" in text
    assert "## Spine control and delta" in text
    assert "Pre-spine control: unavailable" in text
    assert "not computable" in text


def test_publish_refuses_surface_errors(tmp_path: Any) -> None:
    """A run with surface errors is never published as a baseline."""
    results = [
        {
            "dataset": "toy",
            "surface": "mahavishnu_hybrid_search",
            "run_id": "r1",
            "recall_at_k": {5: 0.0, 10: 0.0},
            "errors": 1,
        }
    ]

    with pytest.raises(run.PublishRefusedError) as excinfo:
        run.publish(
            results,
            baseline_path=tmp_path / "baseline.json",
            report_path=tmp_path / "RESULTS.md",
        )

    assert excinfo.value.reason == "surface_errors"
    assert not (tmp_path / "baseline.json").exists()


def test_publish_refuses_to_lower_the_floor(tmp_path: Any) -> None:
    """A degraded measurement fails instead of overwriting the floor."""
    baseline = tmp_path / "baseline.json"
    report = tmp_path / "RESULTS.md"
    good = [
        {
            "dataset": "toy",
            "surface": "akosha_search_all_systems",
            "run_id": "r1",
            "recall_at_k": {5: 1.0, 10: 1.0},
        }
    ]
    run.publish(good, baseline_path=baseline, report_path=report)
    degraded = [{**good[0], "run_id": "r2", "recall_at_k": {5: 0.5, 10: 1.0}}]

    with pytest.raises(run.PublishRefusedError) as excinfo:
        run.publish(degraded, baseline_path=baseline, report_path=report)

    assert excinfo.value.reason == "recall_floor_violated"
    stored = json.loads(baseline.read_text(encoding="utf-8"))
    assert stored["datasets"]["toy"]["akosha_search_all_systems"]["run_id"] == "r1"


def test_publish_refuses_fixture_dataset(tmp_path: Any) -> None:
    """The smoke fixture can never become the published baseline."""
    results = [
        {
            "dataset": "smoke",
            "surface": "akosha_search_all_systems",
            "run_id": "r1",
            "recall_at_k": {5: 0.0, 10: 0.0},
        }
    ]

    with pytest.raises(run.PublishRefusedError) as excinfo:
        run.publish(
            results,
            baseline_path=tmp_path / "baseline.json",
            report_path=tmp_path / "RESULTS.md",
        )

    assert excinfo.value.reason == "fixture_dataset"
    assert not (tmp_path / "baseline.json").exists()


def test_publish_refuses_corrupt_baseline(tmp_path: Any) -> None:
    """An unreadable baseline is a refusal, not an empty floor set."""
    baseline = tmp_path / "baseline.json"
    baseline.write_text("{not json", encoding="utf-8")
    results = [
        {
            "dataset": "toy",
            "surface": "akosha_search_all_systems",
            "run_id": "r1",
            "recall_at_k": {5: 0.5, 10: 1.0},
        }
    ]

    with pytest.raises(run.PublishRefusedError) as excinfo:
        run.publish(
            results, baseline_path=baseline, report_path=tmp_path / "RESULTS.md"
        )

    assert excinfo.value.reason == "baseline_unreadable"


def test_publish_keeps_existing_cutoffs_when_k_set_shrinks(tmp_path: Any) -> None:
    """Publishing with a smaller --k set must not drop the other floors."""
    baseline = tmp_path / "baseline.json"
    report = tmp_path / "RESULTS.md"
    full = [
        {
            "dataset": "toy",
            "surface": "akosha_search_all_systems",
            "run_id": "r1",
            "recall_at_k": {5: 1.0, 10: 1.0},
        }
    ]
    run.publish(full, baseline_path=baseline, report_path=report)
    partial = [
        {
            "dataset": "toy",
            "surface": "akosha_search_all_systems",
            "run_id": "r2",
            "recall_at_k": {5: 1.0},
        }
    ]

    run.publish(partial, baseline_path=baseline, report_path=report)

    stored = json.loads(baseline.read_text(encoding="utf-8"))
    row = stored["datasets"]["toy"]["akosha_search_all_systems"]
    assert row["recall_at_k"] == {"5": 1.0, "10": 1.0}
    assert row["run_ids"] == {"5": "r2", "10": "r1"}


def test_publish_refuses_empty_results(tmp_path: Any) -> None:
    """There is no baseline to publish from an empty run."""
    with pytest.raises(run.PublishRefusedError) as excinfo:
        run.publish(
            [],
            baseline_path=tmp_path / "baseline.json",
            report_path=tmp_path / "RESULTS.md",
        )

    assert excinfo.value.reason == "no_results"


def test_main_returns_two_on_missing_dataset(tmp_path: Any, capsys: Any) -> None:
    """A dataset that cannot be fetched exits 2 with dataset_fetch_failed."""
    rc = run.main(["--dataset", "absent", "--dataset-dir", str(tmp_path)])

    assert rc == 2
    assert "dataset_fetch_failed" in capsys.readouterr().err


def test_main_refuses_publish_with_limit(tmp_path: Any, capsys: Any) -> None:
    """A partial run is not a baseline."""
    rc = run.main(
        [
            "--dataset",
            "toy",
            "--dataset-dir",
            str(tmp_path),
            "--limit",
            "1",
            "--publish",
        ]
    )

    assert rc == 2
    assert "partial run" in capsys.readouterr().err


def test_main_rejects_invalid_arguments(tmp_path: Any, capsys: Any) -> None:
    """Invalid CLI values exit 2 with a message, not a traceback."""
    assert run.main(["--dataset", "toy", "--limit", "0"]) == 2
    assert run.main(["--dataset", "toy", "--k", "0"]) == 2
    assert run.main(["--dataset", "toy", "--search-limit", "0"]) == 2
    assert "must be >= 1" in capsys.readouterr().err


def test_main_rejects_unknown_surface(tmp_path: Any, capsys: Any) -> None:
    """An unknown surface name exits 2 without a traceback."""
    (tmp_path / "toy.jsonl").write_text(_question_line(), encoding="utf-8")

    rc = run.main(
        ["--dataset", "toy", "--dataset-dir", str(tmp_path), "--surface", "nope"]
    )

    assert rc == 2
    assert "unknown surface" in capsys.readouterr().err


def test_main_runs_end_to_end_and_publishes(tmp_path: Any, monkeypatch: Any) -> None:
    """main runs the surfaces, writes records, and publishes when asked."""
    dataset_dir = tmp_path / "datasets"
    dataset_dir.mkdir()
    (dataset_dir / "toy.jsonl").write_text(_question_line(), encoding="utf-8")
    results_dir = tmp_path / "results"
    baseline = tmp_path / "baseline.json"
    report = tmp_path / "RESULTS.md"

    async def fake_call(surface: Any, query: str, limit: int) -> list[str]:
        if surface.name == "akosha_search_all_systems":
            return ["exp"]
        return []

    monkeypatch.setattr(run, "call_surface", fake_call)
    monkeypatch.setattr(run, "BASELINE_PATH", baseline)
    monkeypatch.setattr(run, "REPORT_PATH", report)

    rc = run.main(
        [
            "--dataset",
            "toy",
            "--dataset-dir",
            str(dataset_dir),
            "--results-dir",
            str(results_dir),
            "--run-id",
            "test-run",
            "--publish",
        ]
    )

    assert rc == 0
    assert (
        results_dir / "toy" / "akosha_search_all_systems" / "test-run.jsonl"
    ).exists()
    assert (
        results_dir / "toy" / "mahavishnu_hybrid_search" / "test-run.jsonl"
    ).exists()
    assert baseline.exists()
    assert (
        "| toy | akosha_search_all_systems | 1.000 | 1.000 | test-run |"
        in report.read_text(encoding="utf-8")
    )


def test_main_returns_one_when_publish_is_refused(
    tmp_path: Any, monkeypatch: Any, capsys: Any
) -> None:
    """Surface errors block publishing with exit 1 and a named reason."""
    dataset_dir = tmp_path / "datasets"
    dataset_dir.mkdir()
    (dataset_dir / "toy.jsonl").write_text(_question_line(), encoding="utf-8")

    async def fake_call(surface: Any, query: str, limit: int) -> list[str]:
        raise surfaces.SurfaceCallError("db down")

    monkeypatch.setattr(run, "call_surface", fake_call)
    monkeypatch.setattr(run, "BASELINE_PATH", tmp_path / "baseline.json")
    monkeypatch.setattr(run, "REPORT_PATH", tmp_path / "RESULTS.md")

    rc = run.main(
        [
            "--dataset",
            "toy",
            "--dataset-dir",
            str(dataset_dir),
            "--results-dir",
            str(tmp_path / "results"),
            "--publish",
        ]
    )

    assert rc == 1
    assert "surface_errors" in capsys.readouterr().err
    assert not (tmp_path / "baseline.json").exists()


def test_metrics_no_prometheus_fallback(monkeypatch: Any) -> None:
    """Without prometheus_client the gauge degrades to no-ops."""
    monkeypatch.setattr(metrics, "_prometheus_available", lambda: False)
    metrics.reset_recall_metrics()

    recall = metrics.get_recall_metrics()
    recall.set_recall("s", "d", 5, 0.5)
    assert isinstance(recall.recall_at_k, metrics._NoOpMetric)

    metrics.reset_recall_metrics()


def test_metrics_set_and_reset_round_trip() -> None:
    """A real gauge records without raising and reset deregisters it."""
    if not metrics._prometheus_available():
        pytest.skip("prometheus_client not installed")
    metrics.reset_recall_metrics()
    recall = metrics.get_recall_metrics()
    assert not isinstance(recall.recall_at_k, metrics._NoOpMetric)
    recall.set_recall("s", "d", 5, 0.5)

    metrics.reset_recall_metrics()
    again = metrics.get_recall_metrics()
    assert not isinstance(again.recall_at_k, metrics._NoOpMetric)
    again.set_recall("s", "d", 5, 1.0)
    metrics.reset_recall_metrics()
