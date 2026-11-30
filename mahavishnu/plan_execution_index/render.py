"""Render the advisory index as markdown.

The rendered document is what a reader actually sees, so three properties
matter more than they look:

**It is deterministic.** The same index renders the same document, byte
for byte, apart from the two date fields. A generated file that changes
whenever it is regenerated is a file nobody trusts -- and the CI gate
that checks it is current would fail on a calendar rollover.

**It is honest about what it is.** The frontmatter says ``kind:
reference``, so the index is not itself a work item, and the body says
where it came from and that nobody should edit it by hand.

**It can be read without the source.** Every column carries a legend,
and a column whose value is a number nobody can interpret is a column
that gets ignored. So the document says what Score is -- and says that
it is a function of the status class and the blocker count, not a
measurement of importance -- and says what Confidence is, and how it
is computed.

**It is a second writer's target, not a second writer.** ``mdformat``
rewrites ``superseded_by: null`` to ``superseded_by:``, and the
generator's ``--check`` compares bytes. So the frontmatter emits the
spelling ``mdformat`` produces -- the same one
``docs/archive-index.md`` already uses -- and the regenerate/format
loop cannot start.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final

from mahavishnu.plan_execution_index.scope import scope_summary_lines

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mahavishnu.plan_execution_index.index import ExecutionIndex
    from mahavishnu.plan_execution_index.ranking import PlanRecommendation
    from mahavishnu.plan_execution_index.scope import ScopeSummary

__all__ = ["render_markdown"]


#: Where the tracked document lives, relative to the repository root.
#: Links in the rendered body are relative to it.
_DOCUMENT_DIR: Final[str] = "docs/plans"

#: The script that writes the document.
_GENERATOR: Final[str] = "scripts/regenerate_execution_index.py"

#: The cell shown when a plan belongs to no bundle.
_NO_BUNDLE: Final[str] = "—"

#: The cell shown when no surface could be resolved at all.
_NO_SURFACE: Final[str] = "not resolved"

#: The signal that records a surface the index could not name, and the
#: words it is rendered as. A signal a reader has to decode is a signal
#: that has not been explained.
_UNCONFIDENT_SURFACE_SIGNAL: Final[str] = "surface_unconfident"
_UNCONFIDENT_SURFACE_WORDS: Final[str] = "surface not named"

#: The documents the index points at.
_RELATED: Final[tuple[tuple[str, str], ...]] = (
    ("Plan index", "PLAN_INDEX.md"),
    ("Archive index", "../archive-index.md"),
    (
        "Design spec",
        "../specs/2026-11-23-execution-index-design.md",
    ),
)

#: The legend. A reader who cannot tell what a number means reads the
#: table as a ranking of importance -- which is not what it is -- and
#: the columns they cannot interpret are the columns they ignore.
_LEGEND: Final[str] = """
## How to read this index

This index is **advisory**: nothing in it dispatches anything. It says where each open plan could run, in what order, and why.

- **Order** — the plan's position in the advisory order. It is an order, not a schedule.
- **Surface** — the *kind* of surface the work should run on (`pool`, `skill`, `engine`, `agent`, `mcp_tool`), chosen by a rule from the plan's own facts.
- **Detail** — the concrete entry the surface names: a pool type or a skill name. When the index can name none, this cell says **why** — the rule that fired, and the fact that no live entry matched.
- **Bundle** — the group of plans the index believes should be implemented together. The **Bundles** table names the verified signal that formed it. `—` means the plan is in no bundle.
- **Score** — a function of the plan's status class (through its priority) and its blocker count. It is **not** a measurement of importance, and it is not comparable across repositories.
- **Confidence** — the probability that the recommendation is **actionable**, not a quality score of the plan. It starts at `1.000` and is **halved for each precondition that is not met**: a surface the index could not name, and each pending blocker. The basis says how the number was computed — `rule` means the deterministic rules below, not a model.
- **Reason** — why the plan sits where it does: the plans it waits on, by name, and the ranking engine's own factors. Nothing in it is a measured estimate.
- **Signals** — the facts behind the row, in the vocabulary the index computes them in.

The priority class behind the Score comes from the plan's own status: `critical` when the plan blocks other work, `high` when it is `partial`, `medium` when it is `active`, and `low` otherwise. A *pending blocker* is a plan that exists and has not shipped — it blocks.

The **Bundles** table has a Confidence column too, and it means something else: it is the confidence of the *shared signal* that formed the bundle — `0.90` for a declared `related_plans` link, `0.80` for a shared `blocks_on` target, `0.70` for a shared implementation repo. It is not a probability and it is not comparable with the plan confidence above.
""".strip()


def render_markdown(
    index: ExecutionIndex,
    *,
    scope_summary: ScopeSummary | None = None,
) -> str:
    """Render the index as markdown.

    ``scope_summary`` is the corpus disclosure: what the corpus held,
    and why each document that was not ranked was not ranked. It is
    passed in rather than derived here because the counts belong to the
    scope layer -- a count written by hand is a count that rots -- and
    a reader who cannot tell "this is all the open work" from "this is
    a filtered subset" cannot read the ranking at all.
    """
    lines: list[str] = []
    lines.extend(_frontmatter(index))
    lines.append("")
    lines.append("# Execution Index — Advisory ranking for open plans")
    lines.append("")
    lines.append(f"> Generated by `{_GENERATOR}`. Do not edit by hand — regenerate it.")
    lines.append("")
    lines.extend(_summary(index, scope_summary))
    lines.append("")
    lines.extend(_legend())
    lines.append("")
    lines.extend(_ranked_plans(index))
    lines.append("")
    lines.extend(_bundles(index))
    lines.append("")
    lines.extend(_related())
    lines.append("")
    return "\n".join(lines)


def _frontmatter(index: ExecutionIndex) -> list[str]:
    """The document's frontmatter block.

    ``superseded_by:`` is written with no value, not ``superseded_by:
    null``. Both parse to ``None``, but ``mdformat`` rewrites the
    ``null`` spelling to the bare one -- and ``--check`` compares bytes,
    so the generator and the formatter would fight over the file
    forever. The bare spelling is what ``mdformat`` produces and what
    ``docs/archive-index.md`` already ships.
    """
    return [
        "---",
        "status: active",
        "role: canonical",
        "kind: reference",
        f"date: {index.generated_at}",
        f"last_reviewed: {index.generated_at}",
        "superseded_by:",
        "blocks_on: []",
        "topic: execution-index",
        'title: "Execution Index — Advisory ranking for open plans"',
        "---",
    ]


def _summary(
    index: ExecutionIndex,
    scope_summary: ScopeSummary | None,
) -> list[str]:
    """The counts a reader wants first.

    The corpus disclosure comes before the counts: a reader who does not
    know the filter cannot read the counts.

    It is ONE list, with no blank line inside it. A blank line inside
    a markdown list makes it a *loose* list, and ``mdformat`` then
    rewrites the whole list with a blank line between every item --
    which would put the generator and the formatter at odds over the
    tracked file's bytes, and keep ``--check`` red for ever.
    """
    lines: list[str] = ["## Summary", ""]
    if scope_summary is not None:
        lines.extend(scope_summary_lines(scope_summary))
    lines.append(f"- Ranked plans: {len(index.plans)}")
    lines.append(f"- Bundles: {len(index.bundles)}")
    return lines


def _legend() -> list[str]:
    """What every column means, and what the numbers are not.

    A legend is not decoration. A reader who cannot tell what a number
    means reads the table as a ranking of importance -- which is not
    what it is -- and the columns they cannot interpret are the columns
    they ignore.
    """
    return _LEGEND.splitlines()


def _ranked_plans(index: ExecutionIndex) -> list[str]:
    """One row per ranked plan."""
    lines = [
        "## Ranked plans",
        "",
    ]
    if not index.plans:
        lines.append("No open plans are in scope.")
        return lines
    by_id = {plan.plan_id: plan for plan in index.plans}
    lines.append(
        "| Order | Plan | Status | Surface | Detail | Bundle | Score | Confidence | Reason "
        "| Signals |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for plan in index.plans:
        bundle = plan.bundle_id or _NO_BUNDLE
        signals = ", ".join(_render_signal(signal, by_id) for signal in plan.signals)
        lines.append(
            "| "
            + " | ".join(
                (
                    str(plan.recommended_order),
                    _link(plan.title, plan.path),
                    _cell(plan.status),
                    _cell(plan.execution_surface or _NO_BUNDLE),
                    _cell(_detail_cell(plan)),
                    _cell(bundle),
                    f"{plan.score:.3f}",
                    _cell(_confidence_cell(plan)),
                    _cell(plan.reason),
                    _cell(signals),
                )
            )
            + " |"
        )
    return lines


def _detail_cell(plan: PlanRecommendation) -> str:
    """The surface's concrete entry, or the reason there is none.

    The surface names a pool type or a skill, and the reason says why
    that surface was chosen. Both travel to the reader: the entry
    because it is the answer, and the reason because without it the
    reader cannot tell a recommendation from a guess.

    When there is no entry, the reason is the only thing there is -- so
    it is shown in its place. A blank cell would leave the reader
    unable to distinguish "the index named nothing" from "the index
    forgot".
    """
    if plan.surface_detail:
        if plan.surface_reason:
            return f"{plan.surface_detail} — {plan.surface_reason}"
        return plan.surface_detail
    if plan.surface_reason:
        return plan.surface_reason
    return _NO_SURFACE


def _confidence_cell(plan: PlanRecommendation) -> str:
    """The confidence, its basis, and why it is not ``1.00``.

    A number on its own does not say which precondition failed, and a
    reader who has to infer it from the Signals column has to know the
    signal vocabulary to do it. So the cell says it.
    """
    cell = f"{plan.confidence:.3f} ({plan.confidence_basis.value}"
    notes: list[str] = []
    if not plan.surface_detail:
        notes.append(_UNCONFIDENT_SURFACE_WORDS)
    if plan.pending_blockers:
        plural = "s" if plan.pending_blockers != 1 else ""
        notes.append(f"{plan.pending_blockers} pending blocker{plural}")
    if notes:
        cell += " — " + ", ".join(notes)
    return cell + ")"


def _render_signal(
    signal: str,
    by_id: Mapping[str, PlanRecommendation],
) -> str:
    """One signal, with the plan it names spelled out.

    A plan id is an opaque hash. ``blocked_by:`` has to name the plan
    it names, or the reader is left with a hash and no way to act on it.
    """
    if signal == _UNCONFIDENT_SURFACE_SIGNAL:
        return _UNCONFIDENT_SURFACE_WORDS
    for prefix in ("blocked_by:", "blocks:"):
        if not signal.startswith(prefix):
            continue
        plan = by_id.get(signal[len(prefix) :])
        if plan is None:
            return _cell(signal)
        return f"{prefix}{_link(plan.title, plan.path)}"
    return _cell(signal)


def _bundles(index: ExecutionIndex) -> list[str]:
    """One row per bundle, naming the verified reasons behind it."""
    lines = [
        "## Bundles",
        "",
    ]
    if not index.bundles:
        lines.append("No bundles — no two open plans share a verified signal.")
        return lines
    lines.append("| Bundle | Plans | Purpose | Confidence | Shared reasons |")
    lines.append("|---|---|---|---|---|")
    titles = {plan.plan_id: plan for plan in index.plans}
    for bundle in index.bundles:
        members = ", ".join(
            _link(titles[plan_id].title, titles[plan_id].path)
            for plan_id in bundle.plans
            if plan_id in titles
        )
        reasons = ", ".join(
            f"{reason.reason} ({reason.provenance.value})"
            for reason in bundle.shared_reasons
        )
        lines.append(
            "| "
            + " | ".join(
                (
                    _cell(bundle.bundle_id),
                    members,
                    _cell(bundle.purpose),
                    f"{bundle.confidence:.2f}",
                    _cell(reasons),
                )
            )
            + " |"
        )
    return lines


def _related() -> list[str]:
    """The documents the index sits beside."""
    lines = ["## Related", ""]
    for label, target in _RELATED:
        lines.append(f"- [{label}]({target})")
    return lines


def _cell(value: str) -> str:
    """A table cell, with the one character that would break the table."""
    return value.replace("|", "\\|")


def _link(title: str, path: str) -> str:
    """A markdown link to the document, relative to the index itself."""
    return f"[{_cell(title)}]({_relative_link(path)})"


def _relative_link(path: str) -> str:
    """The link target for a document, relative to the index.

    The index lives in ``docs/plans/``, so a plan beside it is just its
    file name, and a spec one directory up is ``../specs/...``.
    """
    base = PurePosixPath(_DOCUMENT_DIR)
    target = PurePosixPath(path)
    parts: list[str] = []
    for part in base.parts:
        if not target.parts or target.parts[0] != part:
            break
        parts.append(part)
        target = PurePosixPath(*target.parts[1:])
    prefix = "../" * (len(base.parts) - len(parts))
    return prefix + str(target)
