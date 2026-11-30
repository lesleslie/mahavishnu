"""Corpus-level end-to-end regression on the real corpus.

Every other test in this package builds its own records. This one walks
the **real** corpus -- the fleet's actual plans -- and runs the whole
pipeline over it. It exists because the pipeline can be correct on
every input you invent and still be wrong on the corpus:

- a document the corpus feed skips is a plan nobody is told about;
- a literal ``[]`` in a ``blocks_on`` key is a blocker every plan
  shares, and it merges unrelated work into one execution unit;
- a plan with no ``requirements:`` key has to still get somewhere to
  run;
- and the index must never list itself.

The snapshot is a **copy** of the real ``docs/`` tree, so the tests can
add to it without touching the repository. Nothing here is hand-built:
every record comes from the corpus walk.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from mahavishnu.plan_execution_index.bundles import detect_bundles
from mahavishnu.plan_execution_index.dependencies import (
    build_dependency_graph,
    corpus_from_records,
    resolve_blocker,
)
from mahavishnu.plan_execution_index.facts import facts_from_record
from mahavishnu.plan_execution_index.index import build_index
from mahavishnu.plan_execution_index.render import render_markdown
from mahavishnu.plan_execution_index.scope import (
    ScopeDecision,
    is_in_scope,
    summarize_scope,
)
from mahavishnu.plan_execution_index.surfaces import (
    SurfaceCatalog,
    build_surface_catalog,
)
from mahavishnu.plan_index.cron_core import discover_records

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "regenerate_execution_index.py"

#: The stores the corpus lives in. The snapshot copies these.
_STORES = ("docs/plans", "docs/specs")

_CATALOG = SurfaceCatalog(
    pools=("local",),
    engines=("prefect",),
    skills=("jot-read",),
    agents=(),
    tools=(),
)


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy of the real corpus, in a temporary directory.

    The archives are left out: they are excluded from the corpus anyway,
    and this repository's ``docs/plans/.archive`` has nested 105 levels
    deep -- deep enough that copying it hits the filesystem's own path
    limit.
    """
    root = tmp_path_factory.mktemp("corpus")
    for store in _STORES:
        source = REPO_ROOT / store
        if source.is_dir():
            shutil.copytree(
                source,
                root / store,
                ignore=shutil.ignore_patterns(".archive"),
            )
    return root


def _records(root: Path) -> list[dict[str, object]]:
    """The corpus's records, read from the snapshot."""
    return [asdict(record) for record in discover_records(root)]


def _facts(records: list[dict[str, object]]) -> list:
    """The in-scope plans of the corpus, as facts."""
    facts = []
    for payload in records:
        if is_in_scope(payload) is not ScopeDecision.INCLUDE:
            continue
        body = ""
        path = REPO_ROOT / str(payload.get("path", ""))
        if path.is_file():
            body = path.read_text(encoding="utf-8", errors="replace")
        facts.append(facts_from_record(payload, body, repo="mahavishnu"))
    return facts


def _corpus(records: list[dict[str, object]]) -> dict:
    """Every document the corpus walk read, in scope or not."""
    return corpus_from_records({"mahavishnu": records})


def _graph(facts: list, corpus: dict) -> dict[str, list[str]]:
    """The dependency graph over the corpus."""
    resolutions = {
        fact.plan_id: [
            resolve_blocker(target, repo="mahavishnu", corpus=corpus)
            for target in fact.blocks_on
        ]
        for fact in facts
    }
    return build_dependency_graph(facts, resolutions)


class TestCorpusPipeline:
    def test_execution_index_does_not_count_as_corpus(self, snapshot: Path) -> None:
        """The index indexes the corpus; it is not part of the corpus.

        The regression is for "the index indexes itself": a document that
        appears in its own table is a document whose row changes every
        time it is regenerated.
        """
        before = _records(snapshot)
        assert before, "the snapshot is empty — the fixture is broken"

        staged = snapshot / "docs" / "plans" / "EXECUTION_INDEX.md"
        shutil.copyfile(REPO_ROOT / "docs" / "plans" / "EXECUTION_INDEX.md", staged)

        after = _records(snapshot)
        assert len(after) == len(before), (
            f"staging the index changed the record count: {len(before)} -> {len(after)}"
        )
        paths = {str(record["path"]) for record in after}
        assert "docs/plans/EXECUTION_INDEX.md" not in paths

    def test_literal_empty_blocks_on_never_forms_a_bundle(self, snapshot: Path) -> None:
        """The literal ``[]`` is not a dependency.

        Before the YAML parser was a real parse, ``blocks_on: []`` came
        through as the *string* ``"[]"``, so every plan in the corpus
        appeared to wait on the same thing -- and fifteen of them were in
        scope, which is 105 false bundle pairs.
        """
        records = _records(snapshot)
        facts = _facts(records)
        graph = _graph(facts, _corpus(records))
        bundles = detect_bundles(facts, graph)

        for bundle in bundles:
            for reason in bundle.shared_reasons:
                assert "[]" not in reason.reason, (
                    f"a bundle was formed by the literal []: {reason.reason}"
                )

        for fact in facts:
            assert "[]" not in fact.blocks_on, (
                f"{fact.path} carries the literal [] as a blocker"
            )

    def test_corpus_growth_does_not_crash_builder_and_stale_check_fails(
        self, snapshot: Path
    ) -> None:
        """A corpus that grows leaves the tracked document stale.

        The builder must survive the change, and the gate must notice.
        A gate that does not notice is worse than no gate, because a
        reader trusts the document.
        """
        records = _records(snapshot)
        facts = _facts(records)
        index = build_index(facts, catalog=_CATALOG, corpus=_corpus(records))
        rendered = render_markdown(index)
        assert rendered.startswith("---\n")

        added = snapshot / "docs" / "plans" / "2026-01-01-synthetic-growth.md"
        added.write_text(
            "---\n"
            "status: draft\n"
            "role: implementation\n"
            "kind: plan\n"
            "date: 2026-01-01\n"
            "last_reviewed: 2026-01-01\n"
            "topic: synthetic-growth\n"
            "title: Synthetic Growth\n"
            "---\n"
            "\n"
            "# Synthetic Growth\n",
            encoding="utf-8",
        )

        grown = _facts(_records(snapshot))
        assert len(grown) == len(facts) + 1, "the corpus did not grow"

        # The tracked document, rendered from the corpus as it was, is
        # now stale.
        out = snapshot / "EXECUTION_INDEX.md"
        out.write_text(rendered, encoding="utf-8")
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--check",
                "--repo-root",
                str(snapshot),
                "--out",
                str(out),
            ],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert "stale" in (result.stdout + result.stderr).lower()

    def test_plans_without_requirements_get_an_explicit_reason(
        self, snapshot: Path
    ) -> None:
        """A plan with no requirements still needs somewhere to run.

        It is still in scope -- it is a plan -- and it must not crash the
        builder or fall through with no explanation.
        """
        records = _records(snapshot)
        without = [
            record
            for record in records
            if is_in_scope(record) is ScopeDecision.INCLUDE
            and not record.get("requirements")
        ]
        assert without, "the corpus has no plan without requirements"

        facts = _facts(records)
        index = build_index(
            facts,
            catalog=_CATALOG,
            corpus=_corpus(records),
        )
        by_path = {plan.path: plan for plan in index.plans}
        for record in without:
            plan = by_path.get(str(record["path"]))
            assert plan is not None, f"{record['path']} got no recommendation"
            assert plan.execution_surface is not None

        # The reason the surface gives is explicit about the absence.
        from mahavishnu.plan_execution_index.surfaces import recommend_surface

        for fact in facts:
            if fact.requirements:
                continue
            recommendation = recommend_surface(fact, _CATALOG)
            assert "no declared requirements" in recommendation.reason

    def test_rendered_index_is_self_consistent_and_reproducible(
        self, snapshot: Path
    ) -> None:
        """Two renders agree, and the rows hold together."""
        records = _records(snapshot)
        facts = _facts(records)
        corpus = _corpus(records)

        first = render_markdown(
            build_index(
                facts, catalog=_CATALOG, corpus=corpus, generated_at="2026-01-01"
            )
        )
        second = render_markdown(
            build_index(
                facts, catalog=_CATALOG, corpus=corpus, generated_at="2026-01-01"
            )
        )
        assert first == second

        index = build_index(
            facts, catalog=_CATALOG, corpus=corpus, generated_at="2026-01-01"
        )
        assert [plan.recommended_order for plan in index.plans] == list(
            range(1, len(index.plans) + 1)
        )
        assert len({plan.plan_id for plan in index.plans}) == len(index.plans)

        ranked_ids = {plan.plan_id for plan in index.plans}
        for bundle in index.bundles:
            assert set(bundle.plans) <= ranked_ids, (
                f"bundle {bundle.bundle_id} names a plan outside the ranking"
            )

    def test_execution_index_is_not_listed_in_its_own_table(
        self, snapshot: Path
    ) -> None:
        """The rendered index does not describe itself as open work."""
        records = _records(snapshot)
        facts = _facts(records)
        rendered = render_markdown(
            build_index(
                facts,
                catalog=_CATALOG,
                corpus=_corpus(records),
                generated_at="2026-01-01",
            )
        )
        assert "EXECUTION_INDEX.md" not in rendered

    def test_the_rendered_document_discloses_what_it_left_out(
        self, snapshot: Path
    ) -> None:
        """A reader must be able to tell a subset from the whole.

        "Ranked plans: N" does not say whether the document lists all
        the open work or only the part of it that passed a filter. The
        counts come from the scope layer's own derived numbers.
        """
        records = _records(snapshot)
        facts = _facts(records)
        scope = summarize_scope(records)
        rendered = render_markdown(
            build_index(
                facts,
                catalog=_CATALOG,
                corpus=_corpus(records),
                generated_at="2026-01-01",
            ),
            scope_summary=scope,
        )
        assert f"Corpus documents: {scope.total}" in rendered
        assert f"Excluded from the ranking: {scope.excluded}" in rendered
        assert "Scope: docs/plans/" in rendered

    def test_no_row_claims_a_blocker_probability(
        self, snapshot: Path
    ) -> None:
        """The constant was not a measurement.

        The engine was given no predictions, so "Blocker probability:
        0%" was a hard-coded zero -- and it described the probability
        that the plan blocks OTHERS, not the plan's own blockers.
        """
        records = _records(snapshot)
        facts = _facts(records)
        rendered = render_markdown(
            build_index(
                facts,
                catalog=_CATALOG,
                corpus=_corpus(records),
                generated_at="2026-01-01",
            )
        )
        assert "Blocker probability" not in rendered
        assert "Estimated:" not in rendered

    def test_a_blocked_plan_does_not_publish_a_full_confidence(
        self, snapshot: Path
    ) -> None:
        """The corpus has a plan blocked by pending plans.

        It must not publish ``1.000``: a recommendation for work
        nobody can start is not an actionable recommendation.
        """
        records = _records(snapshot)
        facts = _facts(records)
        index = build_index(
            facts,
            catalog=_CATALOG,
            corpus=_corpus(records),
            generated_at="2026-01-01",
        )
        blocked = [plan for plan in index.plans if plan.pending_blockers > 0]
        assert blocked, "the corpus has no blocked plan to check"
        for plan in blocked:
            assert plan.confidence < 1.0
            assert "blocked by" in plan.reason

    def test_every_row_carries_a_detail_or_says_why_it_has_none(
        self, snapshot: Path
    ) -> None:
        records = _records(snapshot)
        facts = _facts(records)
        index = build_index(
            facts,
            catalog=_CATALOG,
            corpus=_corpus(records),
            generated_at="2026-01-01",
        )
        for plan in index.plans:
            assert plan.surface_detail or plan.surface_reason, (
                f"{plan.path} carries neither a surface entry nor a reason"
            )


class TestTheLiveCatalog:
    def test_the_live_catalog_can_be_read(self) -> None:
        """The catalog is read from the live registries, not a list."""
        catalog = build_surface_catalog()
        assert isinstance(catalog, SurfaceCatalog)
