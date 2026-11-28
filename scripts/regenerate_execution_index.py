#!/usr/bin/env python3
"""Regenerate ``docs/plans/EXECUTION_INDEX.md`` from the plan corpus.

The tracked index is advisory: it recommends an order and a surface for
the fleet's open plans, and it dispatches nothing. It is tracked anyway,
because an advisory index that lives only in someone's terminal is an
index nobody reads, and one that rots silently is worse than no index --
a reader trusts it.

The generator is the only thing that writes the file, and ``--check``
fails when the file has drifted from the corpus. The two date fields are
normalised before the comparison, so a calendar rollover is not reported
as staleness.

The fleet view (``--all-repos``, ``--repos``) is a different document
from the tracked one: it is rendered from whichever sibling repositories
happen to be cloned, so it differs per machine. It is therefore refused
at the tracked path, and written wherever the operator asks instead.

This is a CLI entry point, so ``print()`` is allowed here and nowhere
else in the package.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
from pathlib import Path
import re
import sys
import tomllib
from typing import TYPE_CHECKING, cast

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mahavishnu.plan_execution_index.dependencies import (
    BlockerTarget,
    corpus_from_records,
)
from mahavishnu.plan_execution_index.facts import facts_from_record
from mahavishnu.plan_execution_index.index import build_index
from mahavishnu.plan_execution_index.render import render_markdown
from mahavishnu.plan_execution_index.repos import discover_repo_roots
from mahavishnu.plan_execution_index.scope import ScopeDecision, is_in_scope
from mahavishnu.plan_execution_index.surfaces import (
    build_surface_catalog,
)
from mahavishnu.plan_index.cron_core import discover_records

if TYPE_CHECKING:
    from mahavishnu.plan_execution_index.facts import PlanFacts
    from mahavishnu.plan_index.types import PlanRecordDict

#: Where the tracked document lives.
DEFAULT_OUT = REPO_ROOT / "docs" / "plans" / "EXECUTION_INDEX.md"

#: The ecosystem manifest, which names the repositories.
DEFAULT_MANIFEST = REPO_ROOT / "settings" / "ecosystem.yaml"

#: The two frontmatter fields that carry a date. They are normalised
#: before the staleness comparison so that a calendar rollover is not
#: reported as drift.
_DATE_FIELDS = ("date", "last_reviewed")

_DATE_LINE_RE = re.compile(
    r"^(?P<field>date|last_reviewed):.*$",
    re.MULTILINE,
)


def _normalize_dates(text: str) -> str:
    """The document with its two date fields blanked.

    Two renders of the same corpus are identical apart from the day
    they were made. Comparing the normalised forms measures what the
    document actually says, rather than what day it was said on.
    """
    return _DATE_LINE_RE.sub(
        lambda match: f"{match.group('field')}: <normalised>", text
    )


def collect_facts(
    repo_root: Path,
    *,
    repo_name: str | None = None,
    records: list[PlanRecordDict] | None = None,
) -> list[PlanFacts]:
    """The in-scope plans of one repository.

    ``repo_name`` is the ecosystem manifest's name for the repository --
    the corpus's namespace, and the way a ``blocks_on`` or
    ``related_plans`` target spells a sibling repo's plan. It defaults
    to the directory's own name.

    ``records`` may be supplied when the caller has already walked the
    repository, so the corpus and the facts come from one walk rather
    than two.
    """
    name = repo_name or repo_root.name
    if records is None:
        records = [
            cast("PlanRecordDict", asdict(record))
            for record in discover_records(repo_root)
        ]
    facts: list[PlanFacts] = []
    for payload in records:
        if is_in_scope(payload) is not ScopeDecision.INCLUDE:
            continue
        body = _read_body(repo_root, str(payload.get("path", "")))
        facts.append(facts_from_record(payload, body, repo=name))
    return facts


def collect_corpus(
    records_by_repo: dict[str, list[PlanRecordDict]],
) -> dict[str, BlockerTarget]:
    """Every document the index read, in scope or not.

    The corpus covers the documents that are *not* ranked too: a shipped
    plan is out of scope for the ranking but still in the corpus, so a
    blocker that has shipped resolves RESOLVED rather than MISSING.
    """
    return corpus_from_records(records_by_repo)


def _read_body(repo_root: Path, relative_path: str) -> str:
    """The document's body, for the advisory facts scraped from it."""
    path = repo_root / relative_path
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _records_by_repo(
    repo_roots: list[tuple[str, Path]],
) -> dict[str, list[PlanRecordDict]]:
    """The records of each named repository, keyed by the manifest name."""
    out: dict[str, list[PlanRecordDict]] = {}
    for name, root in repo_roots:
        records = discover_records(root)
        out[name] = [cast("PlanRecordDict", asdict(record)) for record in records]
    return out


def _render(
    repo_roots: list[tuple[str, Path]],
) -> tuple[str, int, int]:
    """Render the index for the given repositories.

    Returns the document, the plan count and the bundle count.
    """
    by_repo = _records_by_repo(repo_roots)
    corpus = collect_corpus(by_repo)

    facts: list[PlanFacts] = []
    for name, root in repo_roots:
        facts.extend(collect_facts(root, repo_name=name, records=by_repo[name]))

    index = build_index(
        facts,
        catalog=build_surface_catalog(),
        corpus=corpus,
    )
    document = render_markdown(index)
    return document, len(index.plans), len(index.bundles)


def build_parser() -> argparse.ArgumentParser:
    """The generator's command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="the corpus root (default: this repository)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help="where to write, or to check (default: docs/plans/EXECUTION_INDEX.md)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify the document is current instead of writing it",
    )
    parser.add_argument(
        "--all-repos",
        action="store_true",
        help="render the fleet view across every repository in the manifest",
    )
    parser.add_argument(
        "--repos",
        default="",
        help="comma-separated manifest repo names to include",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="the ecosystem manifest (default: settings/ecosystem.yaml)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Write the index, or with ``--check``, verify it is current.

    Exit 0 = current. Exit 1 = stale. Exit 2 = misconfigured.
    """
    args = build_parser().parse_args(argv)

    repo_roots = _select_repositories(args)
    if repo_roots is None:
        return 2
    if not repo_roots:
        sys.stderr.write("no repositories selected\n")
        return 2

    fleet = bool(args.all_repos or args.repos)
    if fleet and _is_tracked_path(args.out):
        sys.stderr.write(
            "refusing to write the fleet view to the tracked path "
            f"{DEFAULT_OUT.relative_to(REPO_ROOT)}: a fleet index is rendered "
            "from whichever sibling repositories are cloned, so it differs "
            "per machine. Write the fleet view to another path, for example "
            "--out /tmp/execution-index-fleet.md.\n"
        )
        return 2

    document, plans, bundles = _render(repo_roots)

    if args.check:
        return _check(args.out, document, plans)

    try:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(document, encoding="utf-8")
    except OSError as error:
        sys.stderr.write(f"could not write {args.out}: {error}\n")
        return 2
    print(f"wrote {args.out.name}: {plans} plans, {bundles} bundles")
    return 0


def _check(out: Path, document: str, plans: int) -> int:
    """Report whether the tracked document matches the corpus."""
    try:
        on_disk = out.read_text(encoding="utf-8")
    except OSError:
        on_disk = ""
    if _normalize_dates(on_disk) == _normalize_dates(document):
        print(f"execution index is current: {plans} plans")
        return 0
    sys.stderr.write(
        f"{out} is stale. Regenerate it with: "
        f"python scripts/regenerate_execution_index.py\n"
    )
    return 1


def _canonical_repo_name(repo_root: Path) -> str:
    """The repository's canonical name, independent of the checkout's directory.

    The bundle ids, the blocker resolution and the rendered reasons are
    all keyed by repository name, and the name is written into the
    document. So a name taken from the *directory* would make the
    tracked index depend on where it was generated: a worktree, or a
    clone under any other name, would render a different document, and
    ``--check`` would report staleness that no corpus change caused.

    ``pyproject.toml`` carries the name in tracked metadata, and it
    matches the ecosystem manifest's name for every repository in the
    fleet. The directory name is the fallback for a checkout with no
    ``pyproject.toml``.
    """
    try:
        data = tomllib.loads(
            (repo_root / "pyproject.toml").read_text(encoding="utf-8")
        )
    except (OSError, tomllib.TOMLDecodeError):
        return repo_root.name
    project = data.get("project")
    if not isinstance(project, dict):
        return repo_root.name
    name = project.get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    return repo_root.name


def _select_repositories(
    args: argparse.Namespace,
) -> list[tuple[str, Path]] | None:
    """The repositories to index, as (manifest name, path) pairs.

    None means the manifest itself could not be read.
    """
    if not args.all_repos and not args.repos:
        return [(_canonical_repo_name(args.repo_root), args.repo_root)]

    manifest = args.manifest
    if not manifest.is_absolute():
        manifest = REPO_ROOT / manifest
    roots = discover_repo_roots(manifest)
    if not roots:
        sys.stderr.write(f"no repositories found in {manifest}\n")
        return None

    wanted = {name.strip() for name in args.repos.split(",") if name.strip()}
    selected = [
        (root.name, root.path) for root in roots if not wanted or root.name in wanted
    ]
    missing = wanted - {name for name, _ in selected}
    if missing:
        sys.stderr.write(
            f"no such repository in the manifest: {', '.join(sorted(missing))}\n"
        )
        return None
    return selected


def _is_tracked_path(out: Path) -> bool:
    """Whether ``out`` is the tracked document."""
    try:
        return out.resolve() == DEFAULT_OUT.resolve()
    except OSError:
        return out == DEFAULT_OUT


if __name__ == "__main__":
    raise SystemExit(main())
