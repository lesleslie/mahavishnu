"""Build the advisory ranking as data.

One implementation, three callers: the generator writes the tracked
document, the MCP tool answers an agent, and the CLI answers a
terminal. They cannot disagree, because they are the same call.

**The corpus state travels with the answer.** There are three states
and they mean different things:

- the repository root does not resolve -- there is no corpus here;
- the root resolves but git cannot answer -- the corpus is empty
  *because the walk failed*, not because there is no open work;
- the corpus is genuinely empty -- there is no open work.

A fourth case is reported as the second state: git answers, but the
walk read fewer documents than git tracks -- a tracked plan deleted
without staging the deletion, or one that could not be read. Ranking
that would describe a smaller corpus than the one it claims, and a
write would overwrite the tracked index with it, so the corpus is
unavailable and the reason names the document
(see :mod:`~mahavishnu.plan_execution_index.integrity`).

The middle state is the trap. ``git ls-files`` failing and "every plan
has shipped" produce the same empty list, and a caller that reads
``ranked == []`` as "nothing to do" is wrong in the first case. So the
result carries a :class:`CorpusState` that says which of the three it
is, and a caller that gets an empty ranking can say why.

**The ranking is derived, never cached.** Every call walks the corpus
and re-derives the result, so a plan edited a minute ago appears with
its new status. The tracked document is a *rendering* of this, not the
source of it -- which is why the document and the tool agree when they
are asked the same question at the same moment. It is not why they
cannot drift: the document is a rendering of the corpus at one moment,
and the corpus grows under it. That is why a freshness check runs on
every commit.

**The ecosystem manifest is an input too.** It says which of the names
a plan's requirements carry are repositories, and which are
descriptions -- a plan may name a repository it is not allowed to
publish. The manifest is tracked, and it is read from the tree being
rendered, so the answer is the same on every machine and the same for
the tree and its copy.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from mahavishnu.plan_execution_index.dependencies import (
    PLAN_STORES,
    Corpus,
    corpus_from_records,
)
from mahavishnu.plan_execution_index.facts import facts_from_record
from mahavishnu.plan_execution_index.index import ExecutionIndex, build_index
from mahavishnu.plan_execution_index.integrity import (
    CorpusIntegrityError,
    tracked_corpus_paths,
    verify_corpus,
)
from mahavishnu.plan_execution_index.repos import canonical_repo_name
from mahavishnu.plan_execution_index.scope import (
    CORPUS_DIR_NAMES,
    ScopeDecision,
    ScopeSummary,
    UnmappedStatusError,
    scope_or_raise,
    summarize_scope,
)
from mahavishnu.plan_index.cron_core import discover_records_with_state

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

    from mahavishnu.plan_execution_index.bundles import Bundle
    from mahavishnu.plan_execution_index.facts import PlanFacts
    from mahavishnu.plan_execution_index.ranking import PlanRecommendation
    from mahavishnu.plan_index.types import PlanRecordDict

__all__ = [
    "CorpusState",
    "ExecutionIndexResult",
    "build_execution_index",
    "build_fleet_execution_index",
    "collect_corpus",
    "collect_facts",
    "execution_payload",
    "unavailable_result",
]


# Implements: REQ-EXECIDX-010
@dataclass(frozen=True, slots=True)
class CorpusState:
    """Whether the corpus was readable, and why not when it was not.

    ``available`` is ``True`` when the corpus was walked -- even if the
    walk found nothing. ``reason`` is empty then, and names the failure
    otherwise.
    """

    available: bool
    root: str
    reason: str


@dataclass(frozen=True, slots=True)
class ExecutionIndexResult:
    """The ranking, as data.

    ``index`` is the whole assembled index -- what the renderer draws.
    ``ranked`` is the rows a caller asked for, which may be a subset.
    ``bundles`` are the bundles that still have a member in ``ranked``.
    """

    corpus: CorpusState
    summary: ScopeSummary
    index: ExecutionIndex
    ranked: tuple[PlanRecommendation, ...]
    bundles: tuple[Bundle, ...]
    generated_at: str
    corpus_dirs: tuple[str, ...] = CORPUS_DIR_NAMES

    def filtered_index(self) -> ExecutionIndex:
        """The index as the filters selected it.

        The ranking is a view; this is the view as an index. A caller
        that renders it gets the tracked document's own text, restricted
        to the rows the filter kept -- and the bundles that still have a
        member among them.

        ``all_plans`` carries the whole ranked set alongside it. The
        renderer resolves a row's ``blocks:``/``blocked_by:`` signals
        against that set, so a filtered view still names the plans its
        rows point at; resolving against the filtered rows instead
        leaves the reader holding a bare id for anything the filter
        dropped.
        """
        return ExecutionIndex(
            generated_at=self.index.generated_at,
            plans=self.ranked,
            bundles=self.bundles,
            all_plans=self.index.plans,
        )


def collect_facts(
    repo_root: Path,
    *,
    repo_name: str | None = None,
    records: list[PlanRecordDict] | None = None,
) -> list[PlanFacts]:
    """The in-scope plans of one repository, as facts.

    ``repo_name`` is the ecosystem manifest's name for the repository --
    the corpus's namespace, and the way a ``blocks_on`` or
    ``related_plans`` target spells a sibling repo's plan. It defaults
    to the directory's own name.

    ``records`` may be supplied when the caller has already walked the
    repository, so the corpus and the facts come from one walk rather
    than two.

    **Every record is scope-checked, not only the in-scope ones.**
    :func:`scope_or_raise` refuses to guess: a document whose status
    maps to no lifecycle value raises, and the caller turns that into a
    loud failure. Excluding a record before the check would be exactly
    the silent omission the check exists to prevent.
    """
    name = repo_name or canonical_repo_name(repo_root)
    if records is None:
        records, _ = _records(repo_root)
    facts: list[PlanFacts] = []
    for payload in records:
        try:
            if scope_or_raise(payload) is not ScopeDecision.INCLUDE:
                continue
        except UnmappedStatusError as error:
            # The path is relative to the repository, so in a fleet view
            # it does not say WHICH repository. The corpus namespace
            # does -- it is "<repo>/<path>" everywhere else -- so the
            # error names the document the same way.
            raise UnmappedStatusError(
                path=f"{name}/{error.path}",
                status=error.status,
            ) from error
        facts.append(facts_from_record(payload, repo=name))
    return facts


def collect_corpus(
    records_by_repo: dict[str, list[PlanRecordDict]],
    *,
    roots: dict[str, Path] | None = None,
    tracked: Mapping[str, Collection[str]] | None = None,
) -> Corpus:
    """Every document the index read, in scope or not.

    The corpus covers the documents that are *not* ranked too: a shipped
    plan is out of scope for the ranking but still in the corpus, so a
    blocker that has shipped resolves RESOLVED rather than MISSING.

    ``roots`` maps each repository name to the directory its documents
    were read from. The resolver needs the disk to tell a dangling
    reference from a superseded plan -- in the mapping alone the two
    look exactly the same -- so the roots travel with the corpus.

    ``tracked`` maps each repository name to the paths git tracks in it.
    When it is given the resolver answers "does this document exist
    anywhere" from git's list, not the disk, so an ignored archive copy
    cannot change the document.
    """
    return corpus_from_records(records_by_repo, roots=roots, tracked=tracked)


# Implements: REQ-EXECIDX-009, REQ-EXECIDX-013
def build_execution_index(
    repo_root: Path | None,
    *,
    corpus_dirs: Sequence[str] | None = None,
    repo_name: str | None = None,
    limit: int | None = None,
    bundle: str | None = None,
    needs: str | None = None,
    status: str | None = None,
    generated_at: str | None = None,
) -> ExecutionIndexResult:
    """Walk the corpus, rank it, and return the ranking as data.

    ``corpus_dirs`` names the directories under ``docs/`` to read; the
    default is the execution index's own corpus.

    ``limit``, ``bundle``, ``needs`` and ``status`` filter the rows. They
    are applied to the *result*, never to the walk: the walk always
    reads the whole corpus, because a filtered corpus is a different
    corpus and the blockers would resolve differently.

    The filters are independent, and a row must satisfy every one that
    is given.

    ``repo_root`` may be ``None``, which means "there is no corpus
    here". That is a different answer from "the corpus is empty", and
    the result says which one it is.

    **Raises** :class:`~mahavishnu.plan_execution_index.scope.UnmappedStatusError`
    when a document in the corpus carries a status nobody can map. That
    is the loud failure the scope table exists to produce: a document
    the index cannot read is a question, not an exclusion.
    """
    if repo_root is None:
        return unavailable_result(
            "", "repository root not found", generated_at=generated_at
        )
    root = Path(repo_root)
    name = repo_name or canonical_repo_name(root)
    return _build_ranks(
        [(name, root)],
        corpus_dirs=corpus_dirs,
        limit=limit,
        bundle=bundle,
        needs=needs,
        status=status,
        generated_at=generated_at,
    )


def build_fleet_execution_index(
    repo_roots: Sequence[tuple[str, Path]],
    *,
    corpus_dirs: Sequence[str] | None = None,
    generated_at: str | None = None,
) -> ExecutionIndexResult:
    """The ranking over several repositories -- the fleet view.

    Each entry is a ``(manifest name, path)`` pair: the manifest name
    is the corpus namespace, and the path is where the repository is
    on this machine. The fleet view is machine-dependent by
    construction -- it reads whichever siblings are cloned -- and its
    corpus state says so.
    """
    return _build_ranks(
        list(repo_roots),
        corpus_dirs=corpus_dirs,
        limit=None,
        bundle=None,
        needs=None,
        status=None,
        generated_at=generated_at,
    )


def _build_ranks(
    repo_roots: list[tuple[str, Path]],
    *,
    corpus_dirs: Sequence[str] | None,
    limit: int | None,
    bundle: str | None,
    needs: str | None,
    status: str | None,
    generated_at: str | None,
) -> ExecutionIndexResult:
    """The shared core: walk, rank, filter.

    Both the single-repository and the fleet entry points come through
    here, so the two cannot drift. The corpus state is the first
    failure any repository reported: a fleet view is available only if
    every repository it was asked for was readable.
    """
    dirs = tuple(corpus_dirs) if corpus_dirs is not None else CORPUS_DIR_NAMES
    by_repo: dict[str, list[PlanRecordDict]] = {}
    roots: dict[str, Path] = {}
    tracked_by_repo: dict[str, frozenset[str]] = {}
    facts: list[PlanFacts] = []
    unavailable: str | None = None
    unavailable_root = ""

    for name, raw_root in repo_roots:
        root = Path(raw_root)
        if not root.is_dir():
            if unavailable is None:
                unavailable = "repository root not found"
                unavailable_root = str(root)
            continue
        records, git_ok = _records(root, dirs)
        if not git_ok:
            # git could not answer. An empty corpus here is a failure,
            # not an absence of work -- and the two must not look alike.
            # The answer comes from the SAME fork the walk used, so the
            # two cannot disagree.
            if unavailable is None:
                unavailable = "git could not list the tracked corpus"
                unavailable_root = str(root)
            continue
        tracked, integrity_error = _verified_tracked_paths(name, root, dirs, records)
        if integrity_error is not None:
            # The walk read a smaller corpus than git tracks. Ranking it
            # would render -- and a write would overwrite the tracked
            # document with -- a corpus that is not the one it claims to
            # describe, so the corpus is unavailable, and says why.
            if unavailable is None:
                unavailable = integrity_error
                unavailable_root = str(root)
            continue
        by_repo[name] = records
        roots[name] = root
        tracked_by_repo[name] = tracked
        facts.extend(collect_facts(root, repo_name=name, records=records))

    if unavailable is not None:
        # The root that failed, not the first one: a caller remediating
        # from ``corpus.root`` has to be sent to the repository that
        # could not be read.
        return unavailable_result(
            unavailable_root,
            unavailable,
            generated_at=generated_at,
        )

    summary = summarize_scope(
        record for records in by_repo.values() for record in records
    )
    index = build_index(
        facts,
        corpus=collect_corpus(by_repo, roots=roots, tracked=tracked_by_repo),
        generated_at=generated_at,
    )

    ranked = _filter_rows(index.plans, bundle=bundle, needs=needs, status=status)
    if limit is not None:
        # A negative limit means "no rows", not "every row". Truncating
        # to a negative index would show the whole ranking, which is the
        # opposite of what the number says.
        ranked = ranked[: max(limit, 0)]
    surviving = {row.plan_id for row in ranked}
    bundles = tuple(b for b in index.bundles if surviving.intersection(b.plans))

    return ExecutionIndexResult(
        corpus=CorpusState(
            available=True,
            root=str(repo_roots[0][1]) if repo_roots else "",
            reason="",
        ),
        summary=summary,
        index=index,
        ranked=ranked,
        bundles=bundles,
        generated_at=index.generated_at,
        corpus_dirs=dirs,
    )


def _verified_tracked_paths(
    name: str,
    root: Path,
    dirs: Sequence[str],
    records: list[PlanRecordDict],
) -> tuple[frozenset[str], str | None]:
    """git's tracked list for one repository, and why the walk cannot be trusted.

    The second element is ``None`` when every tracked candidate became a
    record -- including when there are none, which is a genuinely empty
    corpus and not a failure -- and otherwise the reason, naming the
    documents.

    The list covers the plan and spec stores as well as ``dirs``: the
    resolver's "does this exist anywhere" question reaches them even when
    the walk was narrowed.
    """
    stores = tuple(store.removeprefix("docs/").rstrip("/") for store in PLAN_STORES)
    listed = tracked_corpus_paths(root, (*dirs, *(s for s in stores if s not in dirs)))
    if listed is None:
        return frozenset(), "git could not list the tracked corpus"
    record_paths = (str(record.get("path", "")) for record in records)
    try:
        verify_corpus(name, root, dirs, record_paths, listed)
    except CorpusIntegrityError as error:
        return listed, str(error)
    return listed, None


def _filter_rows(
    rows: tuple[PlanRecommendation, ...],
    *,
    bundle: str | None,
    needs: str | None,
    status: str | None,
) -> tuple[PlanRecommendation, ...]:
    """The rows that satisfy every filter that was given."""
    kept = rows
    if bundle is not None:
        kept = tuple(row for row in kept if row.bundle_id == bundle)
    if status is not None:
        kept = tuple(row for row in kept if row.status == status)
    if needs is not None:
        needle = needs.casefold()
        kept = tuple(row for row in kept if needle in row.needs.casefold())
    return kept


def execution_payload(result: ExecutionIndexResult) -> dict[str, Any]:
    """The ranking as the payload both callers return.

    The MCP tool and the CLI answer the same question, so they return
    the same payload. One implementation, so they cannot drift -- and a
    caller that learned the shape from one of them is not misled by the
    other.

    ``status`` is ``"ok"`` when the query ran against a readable corpus
    and ``"degraded"`` when there was no corpus to read. A client that
    branches on the status alone must not read "the corpus could not be
    read" as success -- so the status says it, and the corpus state says
    why.
    """
    by_id = {plan.plan_id: plan for plan in result.index.plans}
    return {
        "corpus": asdict(result.corpus),
        "summary": asdict(result.summary),
        "ranked": [asdict(row) for row in result.ranked],
        "bundles": [_bundle_payload(bundle, by_id) for bundle in result.bundles],
        "status": "ok" if result.corpus.available else "degraded",
    }


def _bundle_payload(
    bundle: Bundle, by_id: Mapping[str, PlanRecommendation]
) -> dict[str, Any]:
    """One bundle, with its membership in a form the caller can act on.

    ``bundle.plans`` is a list of plan ids, and a plan id is an opaque
    hash: a caller that receives one cannot report what the bundle
    contains, and cannot find the plan it names. The members therefore
    travel with the title and the path they resolve to.

    A member the corpus did not rank -- one the scope excluded -- is
    carried with its id alone, because there is no title to give it.
    """
    members: list[dict[str, str]] = []
    for plan_id in bundle.plans:
        plan = by_id.get(plan_id)
        if plan is None:
            members.append({"plan_id": plan_id})
            continue
        members.append({"plan_id": plan_id, "title": plan.title, "path": plan.path})
    payload = asdict(bundle)
    payload["members"] = members
    return payload


def unavailable_result(
    root: str,
    reason: str,
    *,
    generated_at: str | None = None,
) -> ExecutionIndexResult:
    """A result that says the corpus could not be read, and why.

    Public because a caller can reach the same state without walking:
    a walk that timed out, a root that never resolved. One
    implementation, so "the corpus is unavailable" looks the same
    whoever says it.
    """
    return ExecutionIndexResult(
        corpus=CorpusState(available=False, root=root, reason=reason),
        summary=ScopeSummary(
            total=0,
            included=0,
            excluded=0,
            needs_evidence=0,
            by_reason=(),
        ),
        index=ExecutionIndex(generated_at=generated_at or "", plans=(), bundles=()),
        ranked=(),
        bundles=(),
        generated_at=generated_at or "",
    )


def _records(
    root: Path, dirs: Sequence[str] | None = None
) -> tuple[list[PlanRecordDict], bool]:
    """The corpus records of one repository, and whether git answered.

    Two filters, both deliberate:

    - **tracked only** -- the corpus is what git tracks, so an untracked
      local draft cannot make the answer depend on the machine it was
      generated on;
    - **unmapped statuses kept** -- a document whose status the scope
      table cannot read has to REACH the scope table, because the scope
      table is what turns it into a loud failure. A corpus that dropped
      it first would report a smaller ranking and say nothing about
      why.

    The second element of the pair is git's own answer to "what does
    this repository track", from the same fork the walk used.
    """
    records, git_ok = discover_records_with_state(
        root,
        tracked_only=True,
        keep_unmapped_status=True,
        corpus_dirs=dirs,
    )
    return [cast("PlanRecordDict", asdict(record)) for record in records], git_ok
