#!/usr/bin/env python3
"""Publish this repository's agents to a user-scope agents directory.

The repository copy of ``.agents/agents/*.md`` is the source of truth. The
user scope (``~/.agents/agents/``) is *derived* from it, never edited by hand.

Inside this repository the project scope already wins over the user scope
(``docs/decisions/agent-curation-strategy.md``: plugin 5 < project 3 < user 4),
so publishing does not change behaviour *here*. It propagates the repo's
version to the other repositories that share the operator's global scope.

Safety rules baked into this script:

* **Repository-relative references are refused by default.** Two forms break
  the same way when a file is published to a user scope:

  * a parent-directory link (``../../AGENTS.md#anchor``) resolves only from
    inside ``<repo>/.agents/agents/``; published to ``~/.agents/agents/`` the
    same link points at ``~/.AGENTS.md``;
  * a repository-root-relative path (``docs/decisions/x.md``) resolves only
    from the repository root; published to ``~/.agents/agents/`` the same
    link points at ``~/.agents/agents/docs/decisions/x.md``.

  A path is repository-root-relative when it is not absolute (it does not
  start with ``/`` or ``~``) and its first segment names a directory that
  exists at the repository root (``.agents``, ``.claude``, ``docs``,
  ``scripts``, ``tests``, ``mahavishnu``). Home-relative and absolute paths resolve the
  same way in every scope and are never refused. Pass
  ``--allow-repo-paths`` to override the refusal.
* **Nothing is ever deleted.** A target file the repository does not own is
  left alone and reported. There is no prune, no cleanup, no force-delete.
* **Symlinks are never followed.** Everything the publisher copies lands in
  the agent catalog and in the prompt context of every later session, so a
  link in the source directory would turn a read into an exfiltration path
  with a very wide blast radius. A symlink — or any path that resolves
  outside the directory it was found in — is skipped and reported by name.
  The read itself opens the path with ``O_NOFOLLOW`` and confirms the
  descriptor is a regular file, so the check and the read cannot be
  separated by a swap in between.
* **No commits, no pushes.** The report says whether the target lives inside
  a git working tree so the operator can review the resulting diff. The
  remote is sanitised first: a remote can carry a token in its userinfo,
  and the report ends up in scrollback and in CI logs.

Selection:

* ``--only NAME`` (repeatable) publishes just the named agents.
* ``--only-shared`` publishes just the agents whose name already exists at
  the target, so the repository's maintained versions of the agents the
  operator already has can propagate without adding the ones the target
  does not have yet.
"""

from __future__ import annotations

import argparse
import errno
import logging
import os
import re
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

logger = logging.getLogger(__name__)

type State = Literal["identical", "drift", "missing"]
type SelectionMode = Literal["all", "names", "shared"]

MODE_CHECK = "check"
MODE_DRY_RUN = "dry-run"
MODE_PUBLISH = "publish"

# A repository-relative reference: a parent-directory segment that only
# resolves from inside ``<repo>/.agents/agents/``. The lookbehind keeps
# ``foo../bar`` and the ellipsis in ``/Users/.../.github`` from matching, and
# the lookahead insists on a ``../`` separator so a bare ellipsis (``...``)
# is never mistaken for a path. The trailing class stops at whitespace and
# the usual prose delimiters so the reported snippet is the reference itself.
_REPO_RELATIVE_REF = re.compile(r"(?<![\w.])\.\.(?=/)[^\s`'\"()\[\],;]*")

# A path-like token: the longest run of characters that could be a path.
# The lookbehind keeps the match from starting inside a longer token, after
# a slash, or after a tilde, so an absolute path (``/Users/someone/x.md``), a
# home-relative path (``~/.claude/agents/x.md``) and a URL
# (``https://example.com/x``) never produce a token that starts at their
# first segment. ``(?!\.\.)`` keeps a parent-directory reference to the
# ``../../`` rule above. The token may hold globs (``*.md``) and
# placeholders (``<name>.md``); it never holds a colon, so a URL scheme is
# cut off before it can be mistaken for a first segment.
_PATH_TOKEN = re.compile(
    r"(?<![\w./~-])(?!\.\.)[A-Za-z0-9_.][A-Za-z0-9_.~*<>+@#-]*"
    r"(?:/[A-Za-z0-9_.~*<>+@#-]+)*"
)


@dataclass(frozen=True)
class AgentPlan:
    """One repository agent and what the target currently holds for it."""

    name: str
    source: Path
    target: Path
    state: State
    relative_refs: tuple[str, ...]


@dataclass(frozen=True)
class SkippedFile:
    """A file the scan refused to read, and why."""

    name: str
    reason: str


@dataclass(frozen=True)
class DirectoryScan:
    """The readable files in a directory and the ones that were refused."""

    files: dict[str, Path]
    names: tuple[str, ...]
    skipped: tuple[SkippedFile, ...]


@dataclass(frozen=True)
class PublishPlan:
    """The full comparison between the repository's agents and the target."""

    source_dir: Path
    target_dir: Path
    repo_root: Path
    agents: tuple[AgentPlan, ...]
    target_names: tuple[str, ...]
    user_only: tuple[str, ...]
    skipped_source: tuple[SkippedFile, ...]
    skipped_target: tuple[SkippedFile, ...]


@dataclass(frozen=True)
class Selection:
    """Which repository agents this run is about."""

    mode: SelectionMode
    names: tuple[str, ...] = ()


@dataclass(frozen=True)
class Partition:
    """Agents split into the ones that may be published and the ones refused."""

    selected: tuple[AgentPlan, ...]
    publishable: tuple[AgentPlan, ...]
    refused: tuple[AgentPlan, ...]
    skipped: tuple[AgentPlan, ...]


def default_source_dir() -> Path:
    """Return the repository's agents directory, derived from this file."""
    return Path(__file__).resolve().parent.parent / ".agents" / "agents"


def default_target_dir() -> Path:
    """Return the user-scope agents directory."""
    return Path.home() / ".agents" / "agents"


def repository_root_for(source_dir: Path) -> Path:
    """Return the repository root that owns *source_dir*.

    The agents live in ``<repo>/.agents/agents/``; a path reference inside
    one of them is relative to ``<repo>``.
    """
    return source_dir.parent.parent


def root_directory_names(repo_root: Path) -> frozenset[str]:
    """Return the names of the directories at *repo_root*."""
    try:
        entries = list(repo_root.iterdir())
    except OSError:
        logger.warning("cannot read the repository root %s", repo_root)
        return frozenset()
    return frozenset(entry.name for entry in entries if entry.is_dir())


def find_relative_refs(text: str) -> tuple[str, ...]:
    """Return the unique repository-relative references found in *text*."""
    refs: list[str] = []
    for match in _REPO_RELATIVE_REF.finditer(text):
        snippet = match.group(0)
        if snippet and snippet not in refs:
            refs.append(snippet)
    return tuple(refs)


def is_repo_scoped(token: str, root_dirs: frozenset[str]) -> bool:
    """Return True when *token* is a path relative to the repository root.

    A repository-scoped path is relative, carries a directory component, and
    its first segment names a directory that exists at the repository root.
    A home-relative path (``~/.agents/agents/x.md``) and an absolute path
    (``/Users/someone/x.md``) resolve the same way in every scope, so the token
    pattern never produces them and they are never refused.
    """
    segments = token.split("/")
    if len(segments) < 2 or not segments[1]:
        return False
    return segments[0] in root_dirs


def find_root_relative_refs(text: str, root_dirs: frozenset[str]) -> tuple[str, ...]:
    """Return the unique repository-root-relative references found in *text*."""
    refs: list[str] = []
    for match in _PATH_TOKEN.finditer(text):
        token = match.group(0)
        if token and is_repo_scoped(token, root_dirs) and token not in refs:
            refs.append(token)
    return tuple(refs)


def is_within(root: Path, path: Path) -> bool:
    """Return True when *path* lies inside *root*.

    Both arguments are expected to be resolved physical paths. The test is
    containment, not string equality, so a path that reaches *root* through
    a link is still recognised as being inside it.
    """
    if path == root:
        return True
    return root in path.parents


def scan_directory(directory: Path) -> DirectoryScan:
    """List the readable files in *directory*, refusing to follow symlinks.

    A path that resolves outside *directory*, and a symlink anywhere inside
    it, is skipped and reported rather than read: the publisher copies bytes
    into the agent catalog, so a link out of the tree is an exfiltration
    path. The names of every ``*.md`` entry are still reported, so an
    unreadable file is disclosed rather than silently dropped.
    """
    if not directory.is_dir():
        return DirectoryScan(files={}, names=(), skipped=())
    root = directory.resolve()
    files: dict[str, Path] = {}
    names: list[str] = []
    skipped: list[SkippedFile] = []
    for path in sorted(directory.glob("*.md")):
        names.append(path.name)
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            skipped.append(
                SkippedFile(path.name, "does not resolve to an existing file")
            )
            continue
        if not is_within(root, resolved):
            skipped.append(SkippedFile(path.name, "resolves outside the directory"))
            continue
        if path.is_symlink():
            skipped.append(SkippedFile(path.name, "symlink — not read"))
            continue
        files[path.name] = path
    return DirectoryScan(files=files, names=tuple(names), skipped=tuple(skipped))


def read_regular_file(path: Path) -> bytes:
    """Read *path*'s bytes without ever following a symlink.

    ``O_NOFOLLOW`` makes the open fail with ``ELOOP`` when *path* is a
    symlink, and ``fstat`` on the descriptor proves that what was opened is
    a regular file — so the check and the read cannot be separated by a
    swap in between.
    """
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, "not a regular file", str(path))
        with os.fdopen(fd, "rb", closefd=False) as stream:
            return stream.read()
    finally:
        os.close(fd)


def build_plan(source_dir: Path, target_dir: Path) -> PublishPlan:
    """Compare the repository's agents with the target's agents."""
    source_scan = scan_directory(source_dir)
    target_scan = scan_directory(target_dir)
    repo_root = repository_root_for(source_dir)
    root_dirs = root_directory_names(repo_root)
    skipped_source = list(source_scan.skipped)
    skipped_target = list(target_scan.skipped)

    plans: list[AgentPlan] = []
    for name, source_path in source_scan.files.items():
        try:
            source_bytes = read_regular_file(source_path)
        except OSError as exc:
            skipped_source.append(
                SkippedFile(name, f"not readable — {exc.strerror or exc}")
            )
            continue
        text = source_bytes.decode("utf-8", errors="replace")
        target_path = target_scan.files.get(name)
        if target_path is None:
            state: State = "missing"
        else:
            try:
                target_bytes = read_regular_file(target_path)
            except OSError as exc:
                skipped_target.append(
                    SkippedFile(name, f"not readable — {exc.strerror or exc}")
                )
                state = "missing"
            else:
                state = "identical" if target_bytes == source_bytes else "drift"
        refs = find_relative_refs(text) + find_root_relative_refs(text, root_dirs)
        plans.append(
            AgentPlan(
                name=name,
                source=source_path,
                target=target_dir / name,
                state=state,
                relative_refs=tuple(dict.fromkeys(refs)),
            )
        )

    user_only = tuple(sorted(set(target_scan.names) - set(source_scan.names)))
    return PublishPlan(
        source_dir=source_dir,
        target_dir=target_dir,
        repo_root=repo_root,
        agents=tuple(plans),
        target_names=tuple(sorted(target_scan.names)),
        user_only=user_only,
        skipped_source=tuple(skipped_source),
        skipped_target=tuple(skipped_target),
    )


def agent_stem(name: str) -> str:
    """Return the agent name without its ``.md`` suffix."""
    return name.removesuffix(".md")


def select_agents(
    plan: PublishPlan, selection: Selection
) -> tuple[tuple[AgentPlan, ...], tuple[AgentPlan, ...]]:
    """Return the (selected, skipped) repository agents for *selection*.

    ``shared`` selects the agents whose name already exists at the target,
    whatever their content — a drifted file is still a shared name.
    """
    if selection.mode == "all":
        return plan.agents, ()
    if selection.mode == "names":
        wanted = {agent_stem(name) for name in selection.names}
        selected = tuple(a for a in plan.agents if agent_stem(a.name) in wanted)
    else:
        shared = set(plan.target_names)
        selected = tuple(a for a in plan.agents if a.name in shared)
    selected_names = {a.name for a in selected}
    skipped = tuple(a for a in plan.agents if a.name not in selected_names)
    return selected, skipped


def partition(
    plan: PublishPlan, allow_repo_paths: bool, selection: Selection
) -> Partition:
    """Split the plan into publishable and refused agents."""
    selected, skipped = select_agents(plan, selection)
    with_refs = tuple(agent for agent in selected if agent.relative_refs)
    if allow_repo_paths:
        return Partition(
            selected=selected, publishable=selected, refused=(), skipped=skipped
        )
    without_refs = tuple(agent for agent in selected if not agent.relative_refs)
    return Partition(
        selected=selected,
        publishable=without_refs,
        refused=with_refs,
        skipped=skipped,
    )


def sanitize_remote(remote: str | None) -> str | None:
    """Return a printable form of *remote* with any credentials removed.

    A remote can carry a secret in its userinfo — ``https://user:token@host  # betterleaks:allow
    /org/repo.git`` — and the report ends up in terminal scrollback and in CI
    logs. Only the scheme, host, port and path are printed; those are enough
    to tell the operator which repository the diff will land in. A remote
    that cannot be parsed confidently is withheld rather than printed raw.
    """
    if not remote:
        return None
    text = remote.strip()
    if not text:
        return None
    if "://" in text:
        try:
            parts = urlsplit(text)
            host = parts.hostname
            port = parts.port
        except ValueError:
            return "<remote withheld>"
        if not parts.scheme or not host:
            return "<remote withheld>"
        netloc = f"{host}:{port}" if port else host
        return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    head, separator, tail = text.partition(":")
    if separator and head and "/" not in head:
        host = head.rpartition("@")[2]
        if host:
            return f"{host}:{tail}"
    return "<remote withheld>"


def git_context(path: Path) -> tuple[Path | None, str | None]:
    """Return the git working tree containing *path* and its origin remote.

    The remote is sanitised before it is returned, so a credential in the
    remote URL never leaves this function. Returns ``(None, None)`` when
    *path* is not inside a git working tree, or when git is unavailable.
    """
    start = path
    while not start.exists() and start != start.parent:
        start = start.parent
    if not start.is_dir():
        return None, None

    try:
        top = subprocess.run(
            ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        logger.warning("git is not available on PATH")
        return None, None
    if top.returncode != 0:
        return None, None

    root = Path(top.stdout.strip())
    remote: str | None = None
    try:
        origin = subprocess.run(
            ["git", "-C", str(root), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        origin = None
    if origin is not None and origin.returncode == 0:
        remote = sanitize_remote(origin.stdout.strip() or None)
    return root, remote


def atomic_write(source: Path, target: Path) -> None:
    """Copy *source*'s bytes to *target* atomically.

    The write side is deliberate and should stay this way: ``mkstemp``
    creates a fresh regular file and ``os.replace`` renames it over the
    destination path. That replaces whatever is at the destination — a
    symlink included — instead of following it. Do not "simplify" this into
    a plain ``open(target, "wb")``, which would write *through* a symlink
    planted at the destination.
    """
    payload = read_regular_file(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(payload)
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, target)
    except OSError:
        tmp_path.unlink(missing_ok=True)
        logger.exception("Failed to publish %s", target)
        raise


def _add_names(lines: list[str], names: tuple[str, ...] | list[str]) -> None:
    """Append a bullet list of *names*, or a ``(none)`` placeholder."""
    if not names:
        lines.append("  (none)")
        return
    for name in names:
        lines.append(f"  - {name}")


def _selection_summary(selection: Selection) -> str:
    """Return the one-line description of what *selection* covers."""
    if selection.mode == "all":
        return "every agent in the repository"
    if selection.mode == "names":
        return "only: " + ", ".join(selection.names)
    return "only-shared (agents whose name already exists at the target)"


def _skipped_reason(selection: Selection) -> str:
    """Return the reason the skipped agents were skipped."""
    if selection.mode == "names":
        return "not named by --only"
    if selection.mode == "shared":
        return "repository-only — the target does not have them"
    return "not selected"


def render_report(
    plan: PublishPlan,
    parts: Partition,
    mode: str,
    to_write: tuple[str, ...],
    written: tuple[str, ...],
    allow_repo_paths: bool,
    selection: Selection,
) -> str:
    """Render the human-readable publish report."""
    lines: list[str] = []

    identical = [a.name for a in parts.publishable if a.state == "identical"]
    drift = [a.name for a in parts.publishable if a.state == "drift"]
    missing = [a.name for a in parts.publishable if a.state == "missing"]
    allowed = [a for a in parts.selected if a.relative_refs and allow_repo_paths]

    lines.append("=== AGENT PUBLISH REPORT ===")
    lines.append(f"source : {plan.source_dir}")
    lines.append(f"target : {plan.target_dir}")
    lines.append(f"repo   : {plan.repo_root}")
    lines.append(f"mode   : {mode}")
    lines.append(f"select : {_selection_summary(selection)}")
    lines.append("")
    lines.append("counts:")
    lines.append(f"  repo agents:          {len(plan.agents):>3}")
    lines.append(f"  selected:             {len(parts.selected):>3}")
    lines.append(f"  publishable:          {len(parts.publishable):>3}")
    lines.append(f"    identical:          {len(identical):>3}")
    lines.append(f"    drift:              {len(drift):>3}")
    lines.append(f"    missing:            {len(missing):>3}")
    lines.append(f"  refused:              {len(parts.refused):>3}")
    lines.append(f"  skipped:              {len(parts.skipped):>3}")
    lines.append(f"  unreadable source:    {len(plan.skipped_source):>3}")
    lines.append(f"  unreadable target:    {len(plan.skipped_target):>3}")
    lines.append(f"  user-scope-only:      {len(plan.user_only):>3}")
    if allowed:
        lines.append(f"  (allowed by --allow-repo-paths: {len(allowed)})")
    lines.append("")

    lines.append("drift (the target differs from the repo):")
    _add_names(lines, drift)
    lines.append("")

    lines.append("missing at the target:")
    _add_names(lines, missing)
    lines.append("")

    lines.append("refused (repository-relative reference in the body):")
    if parts.refused:
        for agent in parts.refused:
            lines.append(f"  - {agent.name}")
            for ref in agent.relative_refs:
                lines.append(f"      {ref}")
        lines.append(
            "  These links only resolve from inside this repository's .agents/agents/."
        )
        lines.append(
            "  Published to the user scope they point at the wrong file."
            " Override with --allow-repo-paths."
        )
    else:
        lines.append("  (none)")
    lines.append("")

    lines.append(f"skipped ({_skipped_reason(selection)}):")
    _add_names(lines, [a.name for a in parts.skipped])
    lines.append("")

    lines.append("unreadable source files (symlink or outside the source tree):")
    if plan.skipped_source:
        for entry in plan.skipped_source:
            lines.append(f"  - {entry.name}")
            lines.append(f"      {entry.reason}")
        lines.append("  These were not read and not published.")
    else:
        lines.append("  (none)")
    lines.append("")

    lines.append("unreadable target files (symlink or outside the target tree):")
    if plan.skipped_target:
        for entry in plan.skipped_target:
            lines.append(f"  - {entry.name}")
            lines.append(f"      {entry.reason}")
        lines.append("  These were not read and not compared; nothing was deleted.")
    else:
        lines.append("  (none)")
    lines.append("")

    lines.append("user-scope-only (not owned by the repo — left alone, never deleted):")
    _add_names(lines, plan.user_only)
    lines.append("")

    if mode == MODE_PUBLISH:
        lines.append(f"wrote {len(written)} file(s):")
        _add_names(lines, written)
    elif mode == MODE_DRY_RUN:
        lines.append(f"would write {len(to_write)} file(s) (nothing was written):")
        _add_names(lines, to_write)
    lines.append("")

    root, remote = git_context(plan.target_dir)
    if root is None:
        lines.append("git: the target is not inside a git working tree.")
        lines.append("     a publish here would not produce a reviewable diff.")
    else:
        lines.append(f"git: the target is inside a git working tree: {root}")
        if remote:
            lines.append(f"     remote: {remote}")
        lines.append("     a publish produces a reviewable diff; this script")
        lines.append("     never commits and never pushes.")
    lines.append("")
    lines.append(
        "nothing at the target is deleted by this script (no prune, no cleanup)."
    )

    if mode == MODE_CHECK:
        lines.append("")
        if drift or missing:
            lines.append("RESULT: drift detected against the target.")
        else:
            lines.append("RESULT: the target matches the repo.")
    elif mode == MODE_DRY_RUN:
        lines.append("")
        lines.append(f"RESULT: nothing written; {len(to_write)} file(s) would change.")
    else:
        lines.append("")
        lines.append(
            f"RESULT: published {len(written)} file(s); "
            f"{len(parts.refused)} agent(s) refused; "
            f"{len(parts.skipped)} agent(s) skipped."
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""
    parser = argparse.ArgumentParser(
        prog="publish_agents.py",
        description=(
            "Publish the repository's agents to a user-scope agents directory. "
            "The repository copy is the source of truth; the user scope is "
            "derived from it."
        ),
        epilog=(
            "Inside this repository the project scope already wins over the "
            "user scope, so a publish changes behaviour only in the other "
            "repositories that share the global scope."
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Report drift against the target. Writes nothing. This is the default.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show exactly what --publish would write, and write nothing.",
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="Copy the repository's agents to the target directory.",
    )
    parser.add_argument(
        "--target-dir",
        type=Path,
        default=None,
        help="Target agents directory (default: ~/.agents/agents).",
    )
    parser.add_argument(
        "--source-dir",
        type=Path,
        default=None,
        help="Source agents directory (default: <repo>/.agents/agents).",
    )
    parser.add_argument(
        "--allow-repo-paths",
        action="store_true",
        help=(
            "Publish agents that contain repository-relative references "
            "(../../ and repository-root-relative paths). Off by default: "
            "such links only resolve inside this repository."
        ),
    )
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="NAME",
        help=(
            "Publish only the named agent (repeatable). The name may be given "
            "with or without its .md suffix. Without --only every publishable "
            "agent is published."
        ),
    )
    parser.add_argument(
        "--only-shared",
        action="store_true",
        help=(
            "Publish only the agents whose name already exists at the target, "
            "so the repository's versions of the agents the operator already "
            "has can propagate without adding the ones the target lacks. "
            "Mutually exclusive with --only."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the publish check (or publish) and return the exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.check and (args.publish or args.dry_run):
        parser.error("--check cannot be combined with --publish or --dry-run")
    if args.only and args.only_shared:
        parser.error("--only cannot be combined with --only-shared")
    if args.dry_run:
        mode = MODE_DRY_RUN
    elif args.publish:
        mode = MODE_PUBLISH
    else:
        mode = MODE_CHECK

    source_dir = (args.source_dir or default_source_dir()).expanduser().resolve()
    target_dir = (args.target_dir or default_target_dir()).expanduser().resolve()

    if not source_dir.is_dir():
        print(
            f"error: source agents directory not found: {source_dir}", file=sys.stderr
        )
        return 2

    plan = build_plan(source_dir, target_dir)

    if args.only:
        known = {agent_stem(a.name) for a in plan.agents}
        unknown = [name for name in args.only if agent_stem(name) not in known]
        if unknown:
            parser.error(
                "--only: no agent named "
                + ", ".join(repr(name) for name in unknown)
                + f" in {source_dir}"
            )
        selection = Selection(mode="names", names=tuple(args.only))
    elif args.only_shared:
        selection = Selection(mode="shared")
    else:
        selection = Selection(mode="all")

    parts = partition(plan, args.allow_repo_paths, selection)

    to_write = tuple(
        agent.name for agent in parts.publishable if agent.state != "identical"
    )
    written: list[str] = []
    if mode == MODE_PUBLISH:
        for agent in parts.publishable:
            if agent.state == "identical":
                continue
            try:
                atomic_write(agent.source, agent.target)
            except OSError:
                print(f"error: failed to write {agent.target}", file=sys.stderr)
                return 2
            written.append(agent.name)

    print(
        render_report(
            plan,
            parts,
            mode,
            to_write,
            tuple(written),
            args.allow_repo_paths,
            selection,
        )
    )

    if mode == MODE_CHECK:
        drifted = [agent for agent in parts.publishable if agent.state != "identical"]
        return 1 if drifted else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
