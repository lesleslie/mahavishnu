"""Corpus inclusion table for the advisory execution index.

This module decides **membership**: whether a document counts as open work
that the execution index should rank. The vocabulary it recognises — the
lifecycle statuses, the roles and the kinds — is defined by
``docs/schemas/document-frontmatter-v1.md``. That schema is the authority
for the vocabulary; this module is the authority for who is in.

Inclusion is a function of (status x role x kind); all three must pass. It
is deliberately not a status filter: an open status on its own admits
documents that are merely "approved and in current use" as work items.

The ``docs/feature-tracking/`` store carries its own status axis. It maps
onto the plan lifecycle exactly as the schema specifies, and the unfilled
template placeholder resolves to no lifecycle value at all — it needs human
evidence, never a guess.

**An unmapped status is a failure, not a silent omission.** A document
the index cannot read is a hole in the ranking, and a hole that is never
named is invisible: the plan does not appear, the count is smaller, and
nothing says a document was left out. :func:`scope_or_raise` is the
strict form for the caller that is building the corpus — it raises
:class:`UnmappedStatusError` rather than handing back a decision the
caller might forget to check.

**The exclusions are part of the answer.** A reader cannot tell "this is
all the open work" from "this is a filtered subset" unless the filter is
stated. :func:`scope_outcome` names the reason each document was left
out, :func:`summarize_scope` counts those reasons, and
:func:`scope_summary_lines` turns the counts into the lines a document
can show. The numbers are derived, never typed in: a count that is
written by hand is a count that rots.

Two things live here that a reader should know are here:

* the *membership vocabulary* — which statuses, roles and kinds are open
  work, and which directories the corpus is drawn from;
* the *exclusion reasons* — why a document was not ranked, one reason per
  document, so that "62 excluded" is a set of answers rather than a
  single shrug.

The renderer owns where these lines appear in the document; this module
owns what they say.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

__all__ = [
    "CORPUS_DIR_NAMES",
    "DEFAULT_KIND",
    "FEATURE_TRACKING_MAP",
    "IN_SCOPE_KINDS",
    "IN_SCOPE_ROLES",
    "LIFECYCLE_STATUSES",
    "OPEN_STATUSES",
    "REASON_LABELS",
    "UNRESOLVED_STATUS_MARKERS",
    "ScopeDecision",
    "ScopeOutcome",
    "ScopeReason",
    "ScopeSummary",
    "UnmappedStatusError",
    "corpus_directory_labels",
    "is_in_scope",
    "normalize_status",
    "scope_or_raise",
    "scope_outcome",
    "scope_summary_lines",
    "summarize_scope",
]


class ScopeDecision(StrEnum):
    """Whether a document is open work that the execution index should rank."""

    INCLUDE = "include"
    EXCLUDE = "exclude"
    NEEDS_EVIDENCE = "needs_evidence"


class ScopeReason(StrEnum):
    """Why a document is in or out of the ranking.

    Exactly one reason per document. A reason that does not exist is a
    reason nobody can act on, so the set is closed: a document is either
    open work, closed work, out of scope by role, out of scope by kind,
    or waiting for a human to say what its status is.
    """

    INCLUDED = "included"
    CLOSED_STATUS = "closed_status"
    ROLE_OUT_OF_SCOPE = "role_out_of_scope"
    KIND_OUT_OF_SCOPE = "kind_out_of_scope"
    UNRESOLVED_STATUS = "unresolved_status"


class UnmappedStatusError(ValueError):
    """A document's status could not be mapped onto the plan lifecycle.

    Raised instead of dropping the document. The index's job is to rank
    the corpus, and a corpus member it cannot read is a hole in that
    ranking that nothing in the document says is there: the plan simply
    does not appear, the "Ranked plans" count is smaller, and the reader
    has no way to know a document was left out.

    The status is not guessed. The unfilled template placeholder
    ``<built|wired|adopted>`` and a status outside every known
    vocabulary both need human evidence, and the design says the
    placeholder "should fail until fixed".

    ``path`` and ``status`` are carried on the exception so a caller can
    name the offending document without parsing the message.
    """

    def __init__(self, path: str, status: str) -> None:
        super().__init__(
            f"{path}: status {status!r} maps to no lifecycle value — the "
            "document cannot be ranked until its status is set"
        )
        self.path = path
        self.status = status


OPEN_STATUSES: Final[frozenset[str]] = frozenset({"draft", "active", "partial"})
IN_SCOPE_ROLES: Final[frozenset[str]] = frozenset(
    {"implementation", "canonical", "umbrella"}
)
IN_SCOPE_KINDS: Final[frozenset[str]] = frozenset({"plan", "spec"})

#: The human-readable label for each exclusion reason, used in the
#: disclosure the document shows.
REASON_LABELS: Final[dict[ScopeReason, str]] = {
    ScopeReason.CLOSED_STATUS: "closed status",
    ScopeReason.ROLE_OUT_OF_SCOPE: "role out of scope",
    ScopeReason.KIND_OUT_OF_SCOPE: "kind out of scope",
    ScopeReason.UNRESOLVED_STATUS: "unresolved status",
}

#: The directories the corpus is drawn from. The walk owns which files it
#: reads; this module owns the *statement* of the corpus, so that a
#: reader of the document learns which directories were searched.
#:
#: The names are the **bare** directory names under ``docs/``. That is
#: the form the walker wants (``repo_root / "docs" / name``) and the
#: form the git pathspec is derived from (``docs/<name>``); the
#: disclosure spelling (``docs/<name>/``) is produced by
#: :func:`corpus_directory_labels`, so the corpus is declared once and
#: spelled two ways by derivation.
#:
#: The feature-tracking store **is** one of them. It was excluded while
#: the index named surfaces: a feature record carries no ``topic:`` and
#: no ``requirements:``, so the surface rules described it wrongly. The
#: requirement rule reads the store's own lifecycle axis instead, and
#: the plan index's registry lists the store as live -- two indexes over
#: one corpus must agree about what is live work.
# Implements: REQ-EXECIDX-006, REQ-EXECIDX-008
CORPUS_DIR_NAMES: Final[tuple[str, ...]] = ("plans", "specs", "feature-tracking")

# The feature-tracking store's own status axis, mapped onto the plan
# lifecycle the way the schema specifies. ``deferred`` stays open: it is
# blocked on a named dependency, and the mapping must not erase that.
FEATURE_TRACKING_MAP: Final[dict[str, str]] = {
    "built": "partial",
    "wired": "complete",
    "adopted": "shipped",
    "deferred": "draft",
}

#: The note the scope disclosure carries when the feature-tracking store
#: is in scope. The store has its own status axis, and the ranked table
#: prints a document's *own* status, so a reader meets values the scope
#: line does not list -- and cannot apply the legend's priority rule to
#: those rows without knowing the mapping. The mapping is what makes
#: the Score's band readable for them.
_FEATURE_STATUS_NOTE: Final[str] = (
    "the feature-tracking store carries its own statuses, mapped onto the "
    "plan lifecycle before the score is read ("
    + ", ".join(
        f"`{raw}` as `{mapped}`"
        for raw, mapped in sorted(FEATURE_TRACKING_MAP.items())
        if mapped in OPEN_STATUSES
    )
    + "); the Status column shows the document's own status"
)

# The unfilled template placeholder: a status that was never chosen.
UNRESOLVED_STATUS_MARKERS: Final[frozenset[str]] = frozenset({"<built|wired|adopted>"})

# The plan lifecycle vocabulary, read from the schema.
LIFECYCLE_STATUSES: Final[frozenset[str]] = frozenset(
    {"draft", "active", "partial", "shipped", "complete"}
)

# The schema's default kind: an omitted kind means a plan.
DEFAULT_KIND: Final[str] = "plan"


def normalize_status(status: str) -> str | None:
    """Map a raw frontmatter status onto the plan lifecycle vocabulary.

    Returns the mapped lifecycle value, or None when the status is the
    unfilled template placeholder and needs human evidence.

    Total: it never raises and never guesses. A status outside every known
    vocabulary resolves to None.
    """
    if not isinstance(status, str):
        return None
    candidate = status.strip()
    if not candidate or candidate in UNRESOLVED_STATUS_MARKERS:
        return None
    mapped = FEATURE_TRACKING_MAP.get(candidate)
    if mapped is not None:
        return mapped
    if candidate in LIFECYCLE_STATUSES:
        return candidate
    return None


@dataclass(frozen=True, slots=True)
class ScopeOutcome:
    """The decision on one document, and the reason for it.

    ``detail`` names the value that decided it -- the status, the role or
    the kind -- so a reader can see *which* value excluded the document
    rather than only that something did.
    """

    decision: ScopeDecision
    reason: ScopeReason
    detail: str


def scope_outcome(record: Mapping[str, object]) -> ScopeOutcome:
    """Decide one document, and say why.

    The order of the checks is the order of the reasons: a status that
    cannot be resolved outranks everything (a document whose status
    nobody knows is a question, not an exclusion), then the status, then
    the role, then the kind. The first check that fails is the reason.
    """
    raw_status = record.get("status")
    status = normalize_status(raw_status) if isinstance(raw_status, str) else None
    if status is None:
        detail = raw_status if isinstance(raw_status, str) else ""
        return ScopeOutcome(
            decision=ScopeDecision.NEEDS_EVIDENCE,
            reason=ScopeReason.UNRESOLVED_STATUS,
            detail=detail,
        )
    if status not in OPEN_STATUSES:
        return ScopeOutcome(
            decision=ScopeDecision.EXCLUDE,
            reason=ScopeReason.CLOSED_STATUS,
            detail=status,
        )

    role = record.get("role")
    if not isinstance(role, str) or role not in IN_SCOPE_ROLES:
        return ScopeOutcome(
            decision=ScopeDecision.EXCLUDE,
            reason=ScopeReason.ROLE_OUT_OF_SCOPE,
            detail=role if isinstance(role, str) else "",
        )

    kind = record.get("kind") or DEFAULT_KIND
    if not isinstance(kind, str) or kind not in IN_SCOPE_KINDS:
        return ScopeOutcome(
            decision=ScopeDecision.EXCLUDE,
            reason=ScopeReason.KIND_OUT_OF_SCOPE,
            detail=kind if isinstance(kind, str) else "",
        )

    return ScopeOutcome(
        decision=ScopeDecision.INCLUDE,
        reason=ScopeReason.INCLUDED,
        detail=status,
    )


def is_in_scope(record: Mapping[str, object]) -> ScopeDecision:
    """Decide whether a plan record is open work this index should rank.

    INCLUDE  -- open work (draft/active/partial) that is a plan or spec
                (role implementation/canonical/umbrella).
    EXCLUDE  -- finished, historical, superseded, or not a work item.
    NEEDS_EVIDENCE -- the status could not be resolved (unfilled
                placeholder, or a status outside every known vocabulary).

    The *reason* is available from :func:`scope_outcome`; this function
    answers only the decision, for the callers that need no more.
    """
    return scope_outcome(record).decision


def scope_or_raise(record: Mapping[str, object]) -> ScopeDecision:
    """The scope decision for a record, refusing to guess.

    :func:`is_in_scope` answers "is this document open work?" and it
    answers it for every document, including the ones whose status it
    cannot map -- those come back ``NEEDS_EVIDENCE``.

    A caller that is BUILDING the corpus cannot use that answer. It has
    to either include the document or say why it cannot, and the only
    reason it cannot is that the status is unreadable. So this function
    raises :class:`UnmappedStatusError` instead of returning a decision
    the caller has to remember to check: a document whose status cannot
    be read is a hole in the ranking, and a hole that is not named is
    invisible.

    EXCLUDE is not an error. A finished, historical or non-work
    document is a legitimate decision, and it is returned as one.
    """
    decision = is_in_scope(record)
    if decision is ScopeDecision.NEEDS_EVIDENCE:
        raw_status = record.get("status")
        raw_path = record.get("path")
        raise UnmappedStatusError(
            path=raw_path if isinstance(raw_path, str) else "<unknown document>",
            status=raw_status if isinstance(raw_status, str) else "",
        )
    return decision


@dataclass(frozen=True, slots=True)
class ScopeSummary:
    """What the corpus held, and what the ranking did with it.

    ``total`` is the number of documents the corpus read. Every one of
    them is accounted for: ``included`` are ranked, ``excluded`` were
    left out for a stated reason, and ``needs_evidence`` were left out
    because nobody could say what their status is. The three always sum
    to ``total``.
    """

    total: int
    included: int
    excluded: int
    needs_evidence: int
    by_reason: tuple[tuple[ScopeReason, int], ...]


def summarize_scope(records: Iterable[Mapping[str, object]]) -> ScopeSummary:
    """Count the corpus and the reasons it was filtered by.

    ``by_reason`` carries one entry per exclusion reason that occurred,
    ordered by reason, so the breakdown is stable and diffable. The
    reasons that did not occur are absent rather than counted as zero:
    a breakdown that lists a reason nobody hit is noise.
    """
    total = 0
    counts: dict[ScopeReason, int] = {}
    for record in records:
        total += 1
        reason = scope_outcome(record).reason
        counts[reason] = counts.get(reason, 0) + 1

    included = counts.get(ScopeReason.INCLUDED, 0)
    needs_evidence = counts.get(ScopeReason.UNRESOLVED_STATUS, 0)
    excluded = sum(
        counts.get(reason, 0)
        for reason in (
            ScopeReason.CLOSED_STATUS,
            ScopeReason.ROLE_OUT_OF_SCOPE,
            ScopeReason.KIND_OUT_OF_SCOPE,
        )
    )
    by_reason = tuple(
        (reason, count)
        for reason, count in sorted(counts.items(), key=lambda item: item[0].value)
        if reason
        not in (
            ScopeReason.INCLUDED,
            ScopeReason.UNRESOLVED_STATUS,
        )
    )
    return ScopeSummary(
        total=total,
        included=included,
        excluded=excluded,
        needs_evidence=needs_evidence,
        by_reason=by_reason,
    )


def corpus_directory_labels(
    corpus_dirs: Sequence[str] = CORPUS_DIR_NAMES,
) -> tuple[str, ...]:
    """The disclosure spelling of the corpus directories.

    ``("docs/plans/", "docs/specs/", "docs/feature-tracking/")`` -- the
    form a reader sees. It is derived from the bare names so the corpus
    is declared once: a scope statement that can drift from the walk is
    a scope statement that lies.
    """
    return tuple(f"docs/{name}/" for name in corpus_dirs)


def scope_summary_lines(
    summary: ScopeSummary,
    *,
    corpus_dirs: Sequence[str] = CORPUS_DIR_NAMES,
) -> tuple[str, ...]:
    """The markdown lines that disclose the corpus and its exclusions.

    The renderer decides where these go; this decides what they say. The
    scope line comes first: a reader who does not know the filter
    cannot read the counts.
    """
    lines = [
        "- Scope: {directories}; kind {kinds}; role {roles}; status {statuses}".format(
            directories=" and ".join(corpus_directory_labels(corpus_dirs)),
            kinds=" or ".join(sorted(IN_SCOPE_KINDS)),
            roles=", ".join(sorted(IN_SCOPE_ROLES)),
            statuses=", ".join(sorted(OPEN_STATUSES)),
        ),
        f"- Corpus documents: {summary.total}",
    ]
    if "feature-tracking" in corpus_dirs:
        lines.append(f"- Status vocabulary: {_FEATURE_STATUS_NOTE}")
    if summary.by_reason:
        breakdown = ", ".join(
            f"{REASON_LABELS[reason]}: {count}" for reason, count in summary.by_reason
        )
        lines.append(f"- Excluded from the ranking: {summary.excluded} ({breakdown})")
    else:
        lines.append(f"- Excluded from the ranking: {summary.excluded}")
    lines.append(f"- Needs evidence: {summary.needs_evidence}")
    return tuple(lines)
