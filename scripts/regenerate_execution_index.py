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

Four rules the corpus obeys, each of which is a way the document could
otherwise be wrong:

- **The corpus is what git tracks.** The walk is filtered by
  ``git ls-files``, so an untracked local draft cannot enter the
  document and make it depend on the machine it was generated on.
- **A document whose status cannot be read is a failure, not an
  omission.** ``scope_or_raise`` raises rather than dropping the
  document, and the generator turns that into exit 2 with the
  document's name. A silently smaller ranking is worse than a loud
  failure, because nothing in the document says what was left out.
- **The corpus carries the repository roots.** The resolver needs the
  disk to tell a dangling reference from a superseded plan, and a
  corpus without roots cannot answer.
- **A name in ``implementation_repo`` is not always a repository.** A
  plan may carry a *description* there on purpose, because naming the
  real repository would publish a name the plan exists to withhold.
  Nothing in the corpus can tell a description from a repository name,
  so the coordination count treats every name as a repository: a count
  that under-reports coordination is worse than one that over-reports
  it. The count reads nothing from the machine -- in particular not
  from the **ecosystem manifest**, which is git-ignored, so a count read
  from it would make this document differ per machine, and a tracked
  index that differs per machine rots silently.
- **The document discloses what it left out.** The counts come from the
  scope layer's own derived numbers, never from a number typed in here.

This is a CLI entry point, so ``print()`` is allowed here and nowhere
else in the package.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mahavishnu.plan_execution_index.api import build_fleet_execution_index
from mahavishnu.plan_execution_index.render import render_markdown
from mahavishnu.plan_execution_index.repos import (
    canonical_repo_name,
    discover_repo_roots,
    package_name,
)
from mahavishnu.plan_execution_index.scope import UnmappedStatusError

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


def _render(
    repo_roots: list[tuple[str, Path]],
) -> tuple[str, int, int, bool, str]:
    """Render the index for the given repositories.

    Returns the document, the plan count, the bundle count, whether the
    corpus was readable, and -- when it was not -- why.

    The generator does not build the ranking: it asks the API for it
    and renders the answer. That is what keeps the tracked document and
    the callable result the same document.
    """
    # An UnmappedStatusError propagates unchanged: it already carries
    # the corpus namespace -- "<repo>/<path>" -- so it names the
    # document the same way in a fleet view as in a single-repository
    # one.
    result = build_fleet_execution_index(repo_roots)

    document = render_markdown(
        result.index,
        scope_summary=result.summary,
        corpus_dirs=result.corpus_dirs,
        # A view over one repository is the same on every machine that
        # has that repository. A view over several reads whichever
        # siblings are cloned, so a plan's blocker status and confidence
        # depend on the machine -- which the document has to say.
        machine_dependent=len(repo_roots) > 1,
    )
    return (
        document,
        len(result.index.plans),
        len(result.index.bundles),
        result.corpus.available,
        result.corpus.reason,
    )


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

    # The refusal comes FIRST. The fleet view is refused at the tracked
    # path whatever the manifest says, and the manifest is often absent
    # -- it is gitignored, so a clean clone has none. Refusing after
    # reading it would report "no repositories found" instead of the
    # refusal, which is the message the operator needs.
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

    repo_roots = _select_repositories(args)
    if repo_roots is None:
        return 2
    if not repo_roots:
        sys.stderr.write("no repositories selected\n")
        return 2

    try:
        document, plans, bundles, available, reason = _render(repo_roots)
    except UnmappedStatusError as error:
        sys.stderr.write(f"{error}\n")
        return 2

    # An unreadable corpus is a FAILURE, not an empty index. The
    # generator is the one thing that writes the tracked document, so
    # writing "Corpus documents: 0" over a document that describes 121
    # documents would destroy the artifact -- and exit 0 would say it
    # had succeeded. "There is no corpus here" and "every plan has
    # shipped" must not look alike, and this is the one place where
    # confusing them destroys a tracked file.
    if not available:
        sys.stderr.write(
            f"the corpus could not be read: {reason}. {args.out} was NOT written.\n"
        )
        return 2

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


def _pyproject_name(repo_root: Path) -> str | None:
    """The repository's name from its ``pyproject.toml``, if it has one.

    ``None`` means the file is absent, unreadable, malformed, or carries
    no ``[project] name`` -- which is different from a repository whose
    name disagrees with the manifest's.
    """
    return package_name(repo_root)


def _select_repositories(
    args: argparse.Namespace,
) -> list[tuple[str, Path]] | None:
    """The repositories to index, as (manifest name, path) pairs.

    None means the manifest itself could not be read, or a repository's
    name disagrees with the manifest's.
    """
    if not args.all_repos and not args.repos:
        return [(canonical_repo_name(args.repo_root), args.repo_root)]

    manifest = args.manifest
    if not manifest.is_absolute():
        manifest = REPO_ROOT / manifest
    roots = discover_repo_roots(manifest)
    if not roots:
        sys.stderr.write(f"no repositories found in {manifest}\n")
        return None

    wanted = {name.strip() for name in args.repos.split(",") if name.strip()}
    selected: list[tuple[str, Path]] = []
    for root in roots:
        if wanted and root.name not in wanted:
            continue
        declared = _pyproject_name(root.path)
        if declared is not None and declared != root.name:
            # The corpus namespace is the manifest's name, and the
            # single-repository view's namespace is the pyproject's
            # name. If they disagree then the same repository has two
            # names, and a cross-repository target resolves against one
            # of them -- so the fleet view and the tracked view would
            # disagree about the same corpus.
            sys.stderr.write(
                f"repository name mismatch: the manifest calls "
                f"{root.path} {root.name!r}, but its pyproject.toml calls "
                f"it {declared!r}. The corpus namespace has to be the same "
                "in both places.\n"
            )
            return None
        selected.append((root.name, root.path))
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
