"""Corpus-level end-to-end regression on the real corpus.

Every other test in this package builds its own records. This one walks
the **real** corpus -- the fleet's actual plans -- and runs the whole
pipeline over it. It exists because the pipeline can be correct on
every input you invent and still be wrong on the corpus:

- a document the corpus feed skips is a plan nobody is told about;
- a literal ``[]`` in a ``blocks_on`` key is a blocker every plan
  shares, and it merges unrelated work into one execution unit;
- a plan with no ``requirements:`` key has to still say what it needs;
- and the index must never list itself.

The snapshot is a **copy** of the real ``docs/`` tree, so the tests can
add to it without touching the repository. Almost nothing here is
hand-built: every record comes from the corpus walk. The one exception
is the blocked-plan guard, which builds its own two-plan corpus so the
invariant stays tested even when the live corpus happens to contain no
blocked plan.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING, Any, cast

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
    CORPUS_DIR_NAMES,
    ScopeDecision,
    is_in_scope,
    summarize_scope,
)
from mahavishnu.plan_execution_index.surfaces import (
    ExecutionSurface,
    recommend_requirement,
)
from mahavishnu.plan_index.cron_core import discover_records

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from mahavishnu.plan_index.types import PlanRecordDict

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "regenerate_execution_index.py"

#: The stores the corpus lives in. The snapshot copies these. The
#: execution index reads three stores; the feature-tracking store is
#: in the corpus, so it is in the snapshot.
_STORES = ("docs/plans", "docs/specs", "docs/feature-tracking")


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy of the real corpus, in a temporary git repository.

    The archives are left out: they are excluded from the corpus anyway,
    and this repository's ``docs/plans/.archive`` has nested 105 levels
    deep -- deep enough that copying it hits the filesystem's own path
    limit.

    **It is a git repository on purpose.** The generator's corpus is what
    git tracks, so a plain directory copy is not a corpus the generator
    can read at all -- it answers "the corpus could not be read", which
    is a different question from "the document is stale". A test that
    means to prove the gate notices a growing corpus has to give it a
    corpus it can read.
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
    subprocess.run(
        ["git", "init", "--quiet"], cwd=root, check=True, capture_output=True
    )
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)
    return root


def _record(plan_id: str, **overrides: Any) -> dict[str, Any]:
    """One minimal plan record for self-contained invariant tests."""
    base: dict[str, Any] = {
        "plan_id": plan_id,
        "path": f"docs/plans/{plan_id}.md",
        "title": f"Plan {plan_id}",
        "status": "active",
        "role": "implementation",
        "topic": "a-workstream-slug",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": [],
        "sha": "0" * 40,
        "repo": "mahavishnu",
        "updated_at_ms": 0,
        "requirements": [{"id": "REQ-A-1"}],
        "related_plans": [],
    }
    base.update(overrides)
    return base


def _records(root: Path) -> list[dict[str, object]]:
    """The corpus's records, read from the snapshot."""
    return [asdict(record) for record in discover_records(root)]


def _facts(records: list[dict[str, object]]) -> list:
    """The in-scope plans of the corpus, as facts."""
    facts = []
    for payload in records:
        if is_in_scope(payload) is not ScopeDecision.INCLUDE:
            continue
        facts.append(facts_from_record(payload, repo="mahavishnu"))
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
        out = snapshot / "EXECUTION_INDEX.md"
        command = [
            sys.executable,
            str(SCRIPT),
            "--repo-root",
            str(snapshot),
            "--out",
            str(out),
        ]
        written = subprocess.run(
            command, capture_output=True, text=True, cwd=REPO_ROOT, check=False
        )
        assert written.returncode == 0, written.stdout + written.stderr
        assert out.read_text(encoding="utf-8").startswith("---\n")

        clean = subprocess.run(
            [*command, "--check"],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        assert clean.returncode == 0, clean.stdout + clean.stderr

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

        # The corpus is what git tracks, so the new document has to be
        # tracked before the generator can see it grow.
        subprocess.run(
            ["git", "add", "-A"], cwd=snapshot, check=True, capture_output=True
        )

        # The tracked document, rendered from the corpus before it grew,
        # is now stale.
        result = subprocess.run(
            [*command, "--check"],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert "stale" in (result.stdout + result.stderr).lower()

    def test_plans_without_requirements_get_an_explicit_need(
        self, snapshot: Path
    ) -> None:
        """A plan with no requirements still says what it needs.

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
            corpus=_corpus(records),
        )
        by_path = {plan.path: plan for plan in index.plans}
        for record in without:
            plan = by_path.get(str(record["path"]))
            assert plan is not None, f"{record['path']} got no recommendation"
            assert plan.execution_surface is not None
            assert plan.needs.strip()

        # The need the rule gives is explicit about the absence.
        for fact in facts:
            if fact.requirements:
                continue
            requirement = recommend_requirement(fact)
            assert requirement.surface.value == "analysis"
            assert requirement.needs == (
                "analysis or decomposition before implementation"
            )

    def test_rendered_index_is_self_consistent_and_reproducible(
        self, snapshot: Path
    ) -> None:
        """Two renders agree, and the rows hold together."""
        records = _records(snapshot)
        facts = _facts(records)
        corpus = _corpus(records)

        first = render_markdown(
            build_index(facts, corpus=corpus, generated_at="2026-01-01")
        )
        second = render_markdown(
            build_index(facts, corpus=corpus, generated_at="2026-01-01")
        )
        assert first == second

        index = build_index(facts, corpus=corpus, generated_at="2026-01-01")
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
                corpus=_corpus(records),
                generated_at="2026-01-01",
            ),
            scope_summary=scope,
        )
        assert f"Corpus documents: {scope.total}" in rendered
        assert f"Excluded from the ranking: {scope.excluded}" in rendered
        assert "Scope: docs/plans/" in rendered

    def test_no_row_claims_a_blocker_probability(self, snapshot: Path) -> None:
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
                corpus=_corpus(records),
                generated_at="2026-01-01",
            )
        )
        assert "Blocker probability" not in rendered
        assert "Estimated:" not in rendered

    def test_a_blocked_plan_does_not_publish_a_full_confidence(self) -> None:
        """A plan blocked by pending plans must not publish ``1.000``.

        A recommendation for work nobody can start is not an actionable
        recommendation. The corpus is built here rather than read from the
        snapshot, so the guard still fires when the live corpus contains
        no blocked plan.
        """
        dependent = _record("dependent", blocks_on=["docs/plans/blocker.md"])
        blocker = _record("blocker")
        facts = [
            facts_from_record(dependent),
            facts_from_record(blocker),
        ]
        corpus = corpus_from_records(
            cast(
                "Mapping[str, Sequence[PlanRecordDict]]",
                {"mahavishnu": [dependent, blocker]},
            )
        )
        index = build_index(
            facts,
            corpus=corpus,
            generated_at="2026-01-01",
        )
        blocked = [plan for plan in index.plans if plan.pending_blockers > 0]
        assert blocked, "the synthetic corpus has no blocked plan to check"
        for plan in blocked:
            assert plan.confidence < 1.0
            assert "blocked by" in plan.reason

    def test_every_row_carries_a_surface_and_a_need(self, snapshot: Path) -> None:
        """No row is half an answer.

        The old index carried a "detail" cell that named a registry
        entry, and a third of the rows were blank because no entry
        matched the plan's topic. Every row now carries the kind of
        work it is and what it needs, and neither is ever blank.
        """
        records = _records(snapshot)
        facts = _facts(records)
        index = build_index(
            facts,
            corpus=_corpus(records),
            generated_at="2026-01-01",
        )
        surfaces = {member.value for member in ExecutionSurface}
        for plan in index.plans:
            assert plan.execution_surface in surfaces, f"{plan.path} carries no surface"
            assert plan.needs.strip(), f"{plan.path} carries no need"


class TestTheDocumentNeedsNoRegistry:
    """The index is a pure function of the corpus and the rules.

    It used to read the pool registry, the skills directory and the MCP
    tool registry at render time, and match the plan's ``topic:``
    against them by substring. That never worked -- a workstream slug
    is not a surface name -- and it made the tracked document depend
    on which registries happened to be live.
    """

    def test_the_render_path_reads_no_registry(self, snapshot: Path) -> None:
        """Nothing in the render path imports a live registry.

        The pool registry, the skills directory and the MCP tool
        registry used to be read at render time. They are gone from the
        render path, so the tracked document no longer depends on which
        registries happen to be live.
        """
        import ast

        package = REPO_ROOT / "mahavishnu" / "plan_execution_index"
        # The whole ``pools`` package, not one module of it: the rule is
        # "the render path reads no live registry", and a registry can
        # live in any module of the package.
        forbidden = ("tool_versions", "pools", "skills", "registry")
        for module in ("surfaces.py", "index.py", "render.py", "ranking.py"):
            tree = ast.parse((package / module).read_text(encoding="utf-8"))
            imported: list[str] = []
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    imported.append(node.module)
                elif isinstance(node, ast.Import):
                    imported.extend(alias.name for alias in node.names)
            for name in imported:
                assert not any(bad in name for bad in forbidden), (
                    f"{module} imports {name}"
                )


class TestTheCorpusAccountsForEveryDocument:
    """Every document the walk read is ranked, excluded with a reason, or
    needing evidence -- and the three counts sum to the total.

    A document that vanishes leaves no trace: the ranking is smaller and
    nothing says so. The scope layer's own invariant is what makes that
    visible, so it is asserted over the real corpus rather than a
    fixture that cannot drift.
    """

    def test_the_three_counts_sum_to_the_total(self, snapshot: Path) -> None:
        records = [
            asdict(record)
            for record in discover_records(
                snapshot,
                keep_unmapped_status=True,
                corpus_dirs=CORPUS_DIR_NAMES,
            )
        ]
        summary = summarize_scope(records)
        assert summary.included + summary.excluded + summary.needs_evidence == (
            summary.total
        )

    def test_the_breakdown_counts_sum_to_the_excluded(self, snapshot: Path) -> None:
        """The breakdown is the excluded documents, by reason.

        ``by_reason`` carries the *exclusion* reasons only -- the
        included and the needs-evidence buckets are counted separately
        and reported on their own lines. So the breakdown sums to
        ``excluded``, not to ``total``.
        """
        records = [
            asdict(record)
            for record in discover_records(
                snapshot,
                keep_unmapped_status=True,
                corpus_dirs=CORPUS_DIR_NAMES,
            )
        ]
        summary = summarize_scope(records)
        assert sum(count for _, count in summary.by_reason) == summary.excluded

    def test_the_feature_store_is_really_in_the_corpus(self, snapshot: Path) -> None:
        """The widening is not a claim -- the store is walked."""
        records = [
            asdict(record)
            for record in discover_records(
                snapshot,
                keep_unmapped_status=True,
                corpus_dirs=CORPUS_DIR_NAMES,
            )
        ]
        stores = {str(record.get("path", "")).split("/")[1] for record in records}
        assert "feature-tracking" in stores
