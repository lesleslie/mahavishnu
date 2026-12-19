"""Regenerate ``docs/archive-index.md`` from the archive directories.

**Why this exists.** Every ``.archive/`` directory in this repo is
gitignored (``.gitignore`` carries ``**/.archive/``), and
``scripts/regenerate_plan_index.py`` deliberately skips archive
directories. The consequence is that the archive is invisible in two
directions at once:

* it is not in ``git``, so a fresh clone has none of it; and
* it is not in ``PLAN_INDEX.md``, so no index points at it either.

Measured on 2026-11-22, mahavishnu carries **421** archived markdown
documents across six archive directories. Without an index, the only way
to find a historical document is ``ls`` — and the only way to find out
whether an archived feature was ever implemented is to read all of them.

This generator writes a **tracked** index that survives a clone. The
archive itself stays untracked (that is the recorded policy, in
``docs/decisions/2026-10-18-archive-completed-plans.md`` rule 3); the
index is what makes the archive's *contents* reachable.

**A link the clone cannot resolve is a broken link.** The archive is
untracked, so on a fresh clone only the handful of documents that
slipped through the policy are present. Rendering every entry as a
markdown link therefore emits hundreds of links that resolve on the
machine that generated the index and nowhere else -- and the merge
gate's ``check-local-links`` hook fails on every tree that lacks the
archive, including a fresh clone and every worktree. So the generator
renders an untracked document's path as a code span and its tracked
counterpart as a link: the reader gets the path either way, and only
the links that survive a clone are links.

**The file has two writers.** This generator writes it, and the
repository's pre-commit hook runs ``mdformat`` over every markdown
file. The hook runs *after* the generator, so the formatter's spelling
is the one that survives — and ``--check`` compares bytes. A generator
whose spelling the formatter rewrites can therefore never be green. So
the generator runs the formatter over its own output (see
:func:`canonical`), and the two agree by construction.

Usage::

    python scripts/regenerate_archive_index.py            # write the index
    python scripts/regenerate_archive_index.py --check    # fail if stale
    python scripts/regenerate_archive_index.py --out PATH
"""

from __future__ import annotations

import argparse
import datetime
import subprocess
import sys
from pathlib import Path
from typing import Any, Final

try:  # pragma: no cover - import guard for direct execution
    import yaml
except ImportError:  # pragma: no cover
    # The house pattern for an optional import (see
    # ``mahavishnu/core/opensearch_constants.py``): no suppression
    # comment. A mypy-style ignore directive suppresses nothing under
    # ty, which is this repo's type checker.
    yaml = None

try:  # pragma: no cover - import guard for direct execution
    import mdformat
    import mdformat.plugins
except ImportError:  # pragma: no cover
    # The formatter is optional in the same way PyYAML is: the script
    # says so plainly and exits, rather than writing bytes the
    # repository's own hook would rewrite.
    mdformat = None

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCS_DIR = REPO_ROOT / "docs"
DEFAULT_OUT = DOCS_DIR / "archive-index.md"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# The plan index already owns a line-anchored frontmatter parser, and
# getting it subtly different is how a corpus ends up with two readings
# of the same file. Reuse it.
from scripts.regenerate_plan_index import (
    extract_frontmatter as extract_frontmatter_shared,
)

# Archive directories, in the order they appear in the index. Each entry
# is (path relative to docs/, human label, lifecycle).
#
# The lifecycle matters: the archive policy
# (``docs/decisions/2026-10-18-archive-completed-plans.md``) governs
# *plans*, and ``docs/plans/.archive/`` is its canonical per-document
# path. The other directories are governed by their own lifecycles — a
# superseded ADR legitimately keeps ``status: draft``, a followup has
# its own closing policy, and ``docs/.archive/`` is bulk provenance that
# never carried per-document frontmatter at all. Applying the plans
# rule to all of them produces a number that overstates the problem by
# more than three times.
ARCHIVE_DIRS: tuple[tuple[str, str, str], ...] = (
    ("plans/.archive", "Plans (`docs/plans/.archive/`)", "plans-archive-policy"),
    ("specs/.archive", "Specs (`docs/specs/.archive/`)", "spec-frontmatter"),
    ("adr/.archive", "ADRs (`docs/adr/.archive/`)", "adr-lifecycle"),
    (
        "decisions/.archive",
        "Decisions (`docs/decisions/.archive/`)",
        "decision-frontmatter",
    ),
    (
        "followups/.archive",
        "Follow-ups (`docs/followups/.archive/`)",
        "followups-lifecycle",
    ),
    (
        "decisions/workflows/.archive",
        "Workflow decisions (`docs/decisions/workflows/.archive/`)",
        "decision-frontmatter",
    ),
    (".archive", "Legacy top-level archive (`docs/.archive/`)", "bulk-provenance"),
)

# The lifecycle whose documents the archive policy governs.
POLICY_LIFECYCLE = "plans-archive-policy"

# Statuses that mean "this document's work is finished". They are the
# ones worth re-assessing, so the index marks them.
CLOSED_STATUSES = frozenset({"shipped", "complete", "superseded"})

# The canonical lifecycle vocabulary, from
# ``docs/schemas/document-frontmatter-v1.md``. A status outside this set
# is not merely "open" — it is not a status the schema defines.
STATUS_VOCABULARY = frozenset({"draft", "active", "partial", "shipped", "complete"})

# ``docs/decisions/2026-10-18-archive-completed-plans.md``:
#   rule 2 -- "Plans being archived must have ``status: shipped`` first.
#             This is the gate."
#   rule 7 -- "Don't archive ``draft`` plans."
STATUS_REQUIRED_FOR_ARCHIVE = "shipped"

STATUS_ORDER = ("active", "partial", "draft", "shipped", "complete", "superseded")

#: The formatter's options, matching the invocation the repository's
#: pre-commit hook uses: ``mdformat --no-codeformatters --number``.
#: ``wrap`` stays at its default ("keep") so the formatter never
#: re-wraps a line -- the file's line breaks are the generator's.
_MDFORMAT_OPTIONS: Final[dict[str, Any]] = {
    "wrap": "keep",
    "number": True,
    "end_of_line": "lf",
    "validate": True,
    "exclude": (),
    "plugin": {},
    "extensions": None,
    "codeformatters": None,
}


def extract_frontmatter(text: str) -> dict[str, Any] | None:
    """Return the parsed YAML mapping from ``text``, or None.

    Thin wrapper over the plan index's parser, so both generators read
    frontmatter the same way.
    """
    if yaml is None:
        return None
    return extract_frontmatter_shared(text, yaml)


def _first_heading(path: Path) -> str:
    """Return the first Markdown H1 in ``path``, or an empty string."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()
    return ""


def _title(meta: dict[str, Any], path: Path) -> str:
    title = meta.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    heading = _first_heading(path)
    return heading or path.stem


def _date_str(value: Any) -> str:
    """Render a frontmatter date as a string.

    PyYAML resolves an unquoted ``date: 2026-11-22`` to a
    ``datetime.date``, not to a string. Comparing it against ``str``
    silently yields an empty date for every document, so the value is
    normalised here instead.
    """
    if isinstance(value, datetime.datetime):
        return value.date().isoformat()
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value.strip()
    return ""


def tracked_archive_files() -> list[str]:
    """Return the tracked files that live under an archive directory.

    The archive policy keeps the archive untracked, but a document can slip
    through. The index has to say which of its links survive a clone, so the
    note is computed rather than asserted.
    """
    try:
        result = subprocess.run(
            ["git", "ls-files", "--", "*/.archive/*"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return []
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


_ARCHIVE_BASENAMES: dict[str, list[Path]] | None = None


def _tracked_archive_note() -> list[str]:
    """Say which of the index's links survive a clone."""
    tracked = tracked_archive_files()
    if not tracked:
        return [
            "Every link below resolves only on a machine that still holds the",
            "untracked archive.",
            "",
        ]
    lines = [
        f"{len(tracked)} archive document(s) are tracked and survive a clone:",
        "",
    ]
    lines.extend(f"- `{path}`" for path in tracked)
    lines.extend(
        [
            "",
            "Every other link below resolves only on a machine that still holds",
            "the untracked archive.",
            "",
        ]
    )
    return lines


def _archive_basenames() -> dict[str, list[Path]]:
    """Index every archived document by file name (built once per run)."""
    global _ARCHIVE_BASENAMES
    if _ARCHIVE_BASENAMES is None:
        index: dict[str, list[Path]] = {}
        for rel_dir, _label, _lifecycle in ARCHIVE_DIRS:
            directory = DOCS_DIR / rel_dir
            if not directory.is_dir():
                continue
            for path in sorted(directory.rglob("*.md")):
                index.setdefault(path.name, []).append(path)
        _ARCHIVE_BASENAMES = index
    return _ARCHIVE_BASENAMES


_LIVE_BASENAMES: dict[str, list[Path]] | None = None


def _live_basenames() -> dict[str, list[Path]]:
    """Index the live (non-archive) documents by file name."""
    global _LIVE_BASENAMES
    if _LIVE_BASENAMES is None:
        index: dict[str, list[Path]] = {}
        for path in sorted(DOCS_DIR.rglob("*.md")):
            if ".archive" in path.parts:
                continue
            index.setdefault(path.name, []).append(path)
        _LIVE_BASENAMES = index
    return _LIVE_BASENAMES


def resolve_superseded_by(superseded: str) -> str:
    """Point a ``superseded_by`` value at the document that exists today.

    An archived document keeps the path its successor had when the pointer
    was written. Once that successor is archived as well, the live path
    resolves nowhere. The successor is still on disk under an archive
    directory, so rewrite the pointer to the archive path — otherwise the
    index sends the reader to a document that does not exist.
    """
    if not superseded or ".archive/" in superseded:
        return superseded
    if (REPO_ROOT / superseded).exists() or (DOCS_DIR / superseded).exists():
        return superseded
    tail = superseded.rsplit("/", 1)[-1]
    if _live_basenames().get(tail):
        return superseded
    matches = _archive_basenames().get(tail, [])
    if len(matches) == 1:
        return matches[0].relative_to(REPO_ROOT).as_posix()
    return superseded


def collect() -> list[dict[str, Any]]:
    """Collect every archived document's metadata."""
    rows: list[dict[str, Any]] = []
    tracked = set(tracked_archive_files())
    for rel_dir, _label, lifecycle in ARCHIVE_DIRS:
        directory = DOCS_DIR / rel_dir
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.md")):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            meta = extract_frontmatter(text) or {}
            status = meta.get("status")
            superseded_by = meta.get("superseded_by")
            rows.append(
                {
                    "archive": rel_dir,
                    "lifecycle": lifecycle,
                    "path": path.relative_to(REPO_ROOT).as_posix(),
                    "link": path.relative_to(DOCS_DIR).as_posix(),
                    "tracked": path.relative_to(REPO_ROOT).as_posix() in tracked,
                    "title": _title(meta, path),
                    "status": status if isinstance(status, str) else "",
                    "role": meta.get("role")
                    if isinstance(meta.get("role"), str)
                    else "",
                    "kind": meta.get("kind")
                    if isinstance(meta.get("kind"), str)
                    else "plan",
                    "date": _date_str(meta.get("date")),
                    "topic": meta.get("topic")
                    if isinstance(meta.get("topic"), str)
                    else "",
                    "superseded_by": resolve_superseded_by(
                        superseded_by if isinstance(superseded_by, str) else ""
                    ),
                }
            )
    return rows


def _status_sort_key(row: dict[str, Any]) -> tuple[int, str, str]:
    status = row["status"]
    try:
        rank = STATUS_ORDER.index(status)
    except ValueError:
        rank = len(STATUS_ORDER)
    return (rank, row["date"], row["path"])


def render(rows: list[dict[str, Any]]) -> str:
    """Render the index markdown."""
    by_archive: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_archive.setdefault(row["archive"], []).append(row)

    closed = [r for r in rows if r["status"] in CLOSED_STATUSES]
    undated = [r for r in rows if not r["date"]]

    # The policy check applies to the documents the policy governs. The
    # other archive directories have their own lifecycles, and a document
    # that is correct under *its* lifecycle is not a violation of this
    # one.
    governed = [r for r in rows if r["lifecycle"] == POLICY_LIFECYCLE]
    off_vocabulary = [
        r for r in governed if r["status"] and r["status"] not in STATUS_VOCABULARY
    ]
    drafts = [r for r in governed if r["status"] == "draft"]
    gate_violations = [
        r
        for r in governed
        if r["status"] and r["status"] != STATUS_REQUIRED_FOR_ARCHIVE
    ]
    missing_gate = [r for r in governed if not r["status"]]

    today = datetime.datetime.now(tz=datetime.UTC).date().isoformat()

    lines: list[str] = [
        "---",
        "status: active",
        "role: canonical",
        "kind: reference",
        "date: " + today,
        "last_reviewed: " + today,
        "superseded_by: null",
        "topic: archive-index",
        'title: "Archive Index — every archived document in this repo"',
        "---",
        "",
        "# Archive Index",
        "",
        "**Generated by** `scripts/regenerate_archive_index.py` — do not edit by hand.",
        "",
        "## Why this file exists",
        "",
        "Almost every `.archive/` directory in this repo is gitignored, and the",
        "plan index deliberately skips archive directories. So the archive is",
        "invisible twice over: it does not survive a clone, and no index points",
        "at it. This file is the index into it, and it *is* tracked.",
        "",
        *_tracked_archive_note(),
        "The archive stays untracked by policy",
        "(`docs/decisions/2026-10-18-archive-completed-plans.md` rule 3 —",
        "`git rm --cached` plus an on-disk `mv`). This index changes nothing",
        "about that policy; it makes the archive's contents reachable without",
        "changing what git stores.",
        "",
        "## What is here",
        "",
        f"- **{len(rows)}** archived documents across **{len(by_archive)}** archive",
        "  directories.",
        f"- **{len(governed)}** of them are archived **plans**, which are the",
        "  documents the archive policy governs (`docs/plans/.archive/`).",
        f"- **{len(closed)}** carry a closed status (`shipped`, `complete` or",
        "  `superseded`) — their work is finished, and they are the documents",
        "  worth re-assessing when a feature is revived.",
        f"- **{len(undated)}** carry no `date` in their frontmatter.",
        "",
        "The other archive directories hold documents under **their own**",
        "lifecycles, not the archive policy: specs, ADRs, follow-up notes,",
        "workflow decisions, and a legacy bulk-provenance directory whose",
        "documents never carried per-document frontmatter. The policy check",
        "below counts only the plans.",
        "",
        "The archived documents themselves are not in git, apart from the",
        "exception listed above. This index lists their paths, titles and",
        "dispositions so a reader knows what exists, what state it was in, and",
        "where to look for it in a working checkout.",
        "",
        "## Archive-policy check",
        "",
        "A measurement of the archived **plans** against the policy recorded in",
        "`docs/decisions/2026-10-18-archive-completed-plans.md` (rule 2: a",
        "document is archived only once its status is `shipped`; rule 7: a",
        "`draft` is not archived). This section reports what the corpus",
        "currently looks like; it does not restate the policy, and it does",
        "not prescribe what to do about any individual document.",
        "",
        "`scripts/audit_doc_frontmatter.py` does not see these documents — its",
        "scan scope is the live stores, and `.archive/` is skipped — so the",
        "numbers below come from this generator's own pass over the archive.",
        "",
        f"Scope: the {len(governed)} archived plans in `docs/plans/.archive/`.",
        "",
        "| Condition | Count |",
        "|---|---|",
        (
            f"| Archived with `status: {STATUS_REQUIRED_FOR_ARCHIVE}` | "
            f"{len(governed) - len(gate_violations) - len(missing_gate)} |"
        ),
        f"| Archived with a different status | {len(gate_violations)} |",
        f"| ...of which `draft` | {len(drafts)} |",
        f"| Archived with no `status` field | {len(missing_gate)} |",
        (
            f"| Carrying a status outside the schema's five-value vocabulary | "
            f"{len(off_vocabulary)} |"
        ),
        "",
    ]
    if off_vocabulary:
        vocabularies = sorted({r["status"] for r in off_vocabulary})
        lines.append(
            "The out-of-vocabulary statuses present in the corpus are: "
            f"{', '.join('`' + v + '`' for v in vocabularies)}. The schema's"
            " lifecycle vocabulary is `draft | active | partial | shipped |"
            " complete`; `superseded` appears in the schema as a **role**"
            " value, not a lifecycle value."
        )
        lines.append("")

    lines.extend(
        [
            "## Re-assessment candidates",
            "",
            "An archived plan whose feature was never implemented is a candidate for",
            "revival. The `status` column is the first filter; the `superseded_by`",
            "column is the second, because a superseded document's successor is",
            "where the current truth lives.",
            "",
        ]
    )

    for rel_dir, label, _lifecycle in ARCHIVE_DIRS:
        group = by_archive.get(rel_dir)
        if not group:
            continue
        group.sort(key=_status_sort_key)
        lines.append(f"## {label}")
        lines.append("")
        lines.append("| Date | Status | Role | Kind | Topic | Document |")
        lines.append("|---|---|---|---|---|---|")
        for row in group:
            superseded = row["superseded_by"]
            title = row["title"].replace("|", "\\|")
            if superseded:
                title += f" → superseded by `{superseded}`"
            # A link the clone cannot resolve is a broken link, and the
            # gate's link check fails on one. Only a tracked document
            # survives a clone, so only a tracked document gets a link;
            # the rest carry their path as a code span, which the
            # reader can still act on.
            # A row without the key is treated as untracked. The failure
            # that would cause is the loud one: a link a clone cannot
            # resolve breaks the gate, while a code span that could have
            # been a link only costs the reader a click.
            document = (
                "[{title}]({path})".format(title=title, path=row["link"])
                if row.get("tracked")
                else "{title} — `{path}`".format(title=title, path=row["link"])
            )
            lines.append(
                "| {date} | {status} | {role} | {kind} | {topic} | {document} |".format(
                    date=row["date"] or "—",
                    status=row["status"] or "—",
                    role=row["role"] or "—",
                    kind=row["kind"] or "—",
                    topic=row["topic"] or "—",
                    document=document,
                )
            )
        lines.append("")

    lines.extend(
        [
            "## Related",
            "",
            "- `docs/plans/PLAN_INDEX.md` — the index for the **live** documents.",
            "  This file is the index for the archived ones.",
            "- `docs/decisions/2026-10-18-archive-completed-plans.md` — the",
            "  archive policy (what may be archived, and the `git rm --cached`",
            "  rule that keeps the archive out of git).",
            "- `docs/decisions/2026-10-15-archive-dir-canonical.md` — which",
            "  directory is canonical for which document kind.",
            "",
        ]
    )
    return "\n".join(lines)


def canonical(text: str) -> str:
    """Return the bytes the formatter would leave behind.

    **Why this exists.** The tracked index has two writers: this
    generator, and the repository's pre-commit hook, which runs
    ``mdformat`` over every markdown file. The hook runs *after* the
    generator, so the formatter's spelling is the one that survives --
    and ``--check`` compares bytes, so a generator whose spelling the
    formatter rewrites can never be green.

    Rather than hand-match the formatter's escaping -- which depends on
    how the formatter parses the *whole* document, and an archived
    plan's title can carry an underscore or an asterisk the formatter
    then escapes -- the generator runs the formatter over its own
    output. Same library, same options, same extensions: the two agree
    by construction, and the tracked file is a fixed point of the
    formatter by definition.
    """
    if mdformat is None:  # pragma: no cover - guarded by main()
        return text
    return mdformat.text(
        text,
        options=_MDFORMAT_OPTIONS,
        extensions=mdformat.plugins.PARSER_EXTENSIONS,
        codeformatters={},
    )


def _display_path(path: Path) -> str:
    """Return ``path`` relative to the repository root when it is inside it.

    ``--out`` accepts any path, including one outside the repository,
    so a path that cannot be made relative is shown as it was given.
    """
    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def empty_corpus_blocks_write(rows: list[dict[str, Any]], existing: str) -> bool:
    """Whether an empty corpus must not replace a populated index.

    The tracked index is a *record* of an archive that lives on other
    machines -- the archive itself is gitignored, by policy. A machine
    that holds no archive has nothing to add to that record, and
    replacing it with an empty index would turn a record into a claim
    that there is no archive.
    """
    return not rows and bool(existing.strip())


def _normalize_dates(text: str) -> str:
    """Blank out the frontmatter date fields for comparison.

    The generated index carries the generation date, so a byte-exact
    comparison would report staleness every time the calendar rolls
    over rather than when the archive actually changes.
    """
    lines = []
    for line in text.splitlines():
        if line.startswith("date: ") or line.startswith("last_reviewed: "):
            key = line.split(":", 1)[0]
            lines.append(f"{key}: <date>")
        else:
            lines.append(line)
    return "\n".join(lines)


def main() -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT),
        help="output path (default: docs/archive-index.md)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit non-zero if the index on disk is stale",
    )
    args = parser.parse_args()

    if yaml is None:
        print(
            "regenerate_archive_index.py: PyYAML is required (pip install pyyaml)",
            file=sys.stderr,
        )
        return 2
    if mdformat is None:
        print(
            "regenerate_archive_index.py: mdformat is required (pip install "
            "mdformat mdformat-frontmatter)",
            file=sys.stderr,
        )
        return 2

    rows = collect()
    content = canonical(render(rows))
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = REPO_ROOT / out_path
    existing = out_path.read_text(encoding="utf-8") if out_path.exists() else ""

    if args.check:
        if not rows:
            # This machine holds no archive. The tracked index records an
            # archive that lives on other machines, so there is nothing
            # here for it to be stale against -- and failing would put
            # every fresh clone's test suite in the red.
            print(
                "no archive documents on disk; the tracked index records an "
                "archive this machine does not have -- nothing to check"
            )
            return 0
        if _normalize_dates(existing) != _normalize_dates(content):
            print(
                f"archive index is stale: {_display_path(out_path)} "
                f"({len(rows)} documents on disk)",
                file=sys.stderr,
            )
            return 1
        print(f"archive index is current: {len(rows)} documents")
        return 0

    if empty_corpus_blocks_write(rows, existing):
        print(
            f"refusing to replace a populated archive index with an empty one: "
            f"{_display_path(out_path)} (this machine holds no archive "
            f"documents)",
            file=sys.stderr,
        )
        return 2

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8")
    print(f"wrote {_display_path(out_path)} ({len(rows)} documents)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
