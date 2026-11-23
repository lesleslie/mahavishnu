#!/usr/bin/env python3
"""Fleet-wide audit of the Oneiric adapter naming convention.

naming-exempt: rule-5c -- this module's subject is the adapter registry
itself, so it may carry the word it polices.

The convention
--------------
"Adapter" is a reserved word in the Bodai fleet. A module is an Oneiric
adapter only if it is registered in the ``oneiric.adapters`` entry-point
group of its repo's ``pyproject.toml``. A registered adapter then lives at

    <package>/adapters/<category>/<provider>.py

with a class named ``*Adapter`` that owns the ``AdapterMetadata`` whose
``category`` equals the directory it sits in. Registration is the marker,
not the directory: a module is an adapter because it registers, never
because of where it sits.

Everything else that adapts one interface to another -- wrappers, clients,
backends, bindings, shells, stores -- must not be named ``*adapter*``. Those
are named for *what* they adapt, not for the fact that they adapt.

The rules this script checks
----------------------------
    R1  a registered adapter that does not sit at the canonical path
    R2  a module under an ``adapters/`` directory at a non-canonical depth
    R3  a registered adapter whose metadata-owning class is not ``*Adapter``
    R4  a module named ``*adapter*`` that is neither registered nor a
        recognised contract module -- residue that must be renamed
    R5  an entry point pointing at a module that does not exist
    R6  a registered adapter whose ``metadata.category`` disagrees with the
        directory it sits in
    R7  a module at the canonical adapter path that does not register -- the
        directory claims "adapter" and the registry disagrees

Usage:
    python scripts/audit_adapter_naming.py
    python scripts/audit_adapter_naming.py --repos mahavishnu,crackerjack
    python scripts/audit_adapter_naming.py --report-only
    python scripts/audit_adapter_naming.py --json

Exits 0 when there are no violations, 1 when there are. ``--report-only``
always exits 0, for producing the inventory without gating on it.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import yaml

REPO_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST: Final[Path] = REPO_ROOT / "settings" / "ecosystem.yaml"
ENTRY_POINT_GROUP: Final[str] = "oneiric.adapters"

#: The substrate package. Oneiric *is* the registry, so its own adapters do
#: not appear in an entry-point group -- ``builtin_adapter_metadata()`` in
#: ``oneiric/adapters/bootstrap.py`` lists them. A module in the substrate
#: that declares an ``AdapterMetadata`` is therefore registered.
SUBSTRATE_PACKAGE: Final[str] = "oneiric"

#: The repos this convention binds are the ones that could carry an adapter
#: at all. That is a property of each repository, not a list of names: a
#: repository declares the ``oneiric.adapters`` entry-point group, or its
#: package carries an ``adapters/`` directory, or it has a module whose name
#: borrows the word.
#:
#: Stating the scope positively is not a style preference. A list of names
#: is a snapshot: it stops auditing a repository the moment that repository
#: grows an adapter, and every ``*-mcp`` server is oneiric-based, so any of
#: them may legitimately grow one. It is also a list of names, and the
#: private repositories in it name projects that exist on one machine only.

#: Modules that legitimately carry "adapter" in their name while not being
#: provider modules: contracts, registries, and shared metadata.
CONTRACT_MODULES: Final[frozenset[str]] = frozenset(
    {
        "adapter_learning.py",
        "adapter_metadata.py",
        "adapter_registry.py",
        "base.py",
        "bootstrap.py",
        "bridge.py",
        "config.py",
        "constants.py",
        "errors.py",
        "exceptions.py",
        "httpx_base.py",
        "metadata.py",
        "metrics.py",
        "protocol.py",
        "protocols.py",
        "registry.py",
        "settings.py",
        "types.py",
        "watcher.py",
        "_lazy.py",
    }
)

#: Directories never walked.
SKIP_DIRS: Final[frozenset[str]] = frozenset(
    {
        ".crackerjack",
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        ".claude",
        "__pycache__",
        "ARCHIVED",
        "build",
        "dist",
        "node_modules",
        "site-packages",
    }
)

_ADAPTER_IN_NAME: Final[re.Pattern[str]] = re.compile(r"adapter", re.IGNORECASE)
_CATEGORY_RE: Final[re.Pattern[str]] = re.compile(
    r"""category\s*=\s*["']([a-z_]+)["']"""
)
_PROVIDER_RE: Final[re.Pattern[str]] = re.compile(
    r"""provider\s*=\s*["']([A-Za-z0-9_.-]+)["']"""
)
_CLASS_RE: Final[re.Pattern[str]] = re.compile(
    r"^class\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE
)
#: A real metadata *assignment* -- the class attribute that holds an
#: ``AdapterMetadata`` instance, whether annotated or not. Requiring the
#: assignment keeps a bare mention of the symbol (in a docstring, a regex, a
#: type annotation) from being read as a declaration.
_ADAPTER_METADATA_RE: Final[re.Pattern[str]] = re.compile(r"=\s*AdapterMetadata\(")

#: A module may claim the Rule 5(c) exemption -- "the subject of this module
#: is the adapter registry itself" -- by recording this marker in its
#: docstring. The marker is the exemption: it has to be written down, in the
#: module it excuses, to count.
EXEMPTION_RE: Final[re.Pattern[str]] = re.compile(
    r"naming-exempt:\s*rule-5c", re.IGNORECASE
)


@dataclass(frozen=True)
class Repo:
    """One repository in the fleet manifest."""

    name: str
    package: str
    path: Path


@dataclass
class Module:
    """One adapter-shaped module, classified against the convention."""

    repo: str
    rel_path: str
    package: str
    category: str | None = None
    provider: str | None = None
    registered: bool = False
    has_metadata: bool = False
    class_name: str | None = None
    exempt: bool = False
    violations: list[str] = field(default_factory=list)

    @property
    def is_contract(self) -> bool:
        """Whether this module is a contract rather than a provider module."""
        return self.rel_path.rsplit("/", 1)[-1] in CONTRACT_MODULES

    @property
    def is_package_marker(self) -> bool:
        """Whether this module is a package ``__init__``.

        A package marker names a directory, not a provider. It cannot
        claim the canonical adapter path and cannot violate it.
        """
        return self.rel_path.rsplit("/", 1)[-1] == "__init__.py"

    @property
    def is_test(self) -> bool:
        """Whether this module is a test.

        A test is named after the thing it exercises, so it inherits its
        subject's naming: it is never a provider module itself, and its own
        shape is not the convention's business. It is still in scope for R4,
        because a test named after a renamed subject must be renamed with it.
        """
        parts = self.rel_path.split("/")
        return "tests" in parts or self.rel_path.endswith("_test.py")

    @property
    def canonical_depth(self) -> bool:
        """Whether the module sits at ``<package>/adapters/<category>/``."""
        parts = self.rel_path.split("/")
        return len(parts) == 4 and parts[0] == self.package and parts[1] == "adapters"


def _declares_adapter_entry_points(repo: Repo) -> bool:
    """Whether the repo registers adapters in the convention's entry-point group."""
    pyproject = repo.path / "pyproject.toml"
    if not pyproject.is_file():
        return False
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError, OSError:
        return False
    groups = data.get("project", {}).get("entry-points", {}) or {}
    return ENTRY_POINT_GROUP in groups


def _has_adapter_package(repo: Repo) -> bool:
    """Whether the repo's package carries an ``adapters/`` directory."""
    return (repo.path / repo.package / "adapters").is_dir()


def _has_adapter_named_module(repo: Repo) -> bool:
    """Whether the repo has a module whose name borrows the word.

    Only the package directory is walked. A repository's tests and docs
    legitimately mention adapters; the package is where a provider module
    would live.
    """
    package_dir = repo.path / repo.package
    if not package_dir.is_dir():
        return False
    for dirpath, dirnames, filenames in os.walk(package_dir):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for filename in filenames:
            if _ADAPTER_IN_NAME.search(filename):
                return True
    return False


def has_adapter_surface(repo: Repo) -> bool:
    """Whether this repository could carry an adapter at all.

    This is the scope of the convention, expressed as a property so that it
    follows the fleet instead of being a snapshot of it.
    """
    return (
        _declares_adapter_entry_points(repo)
        or _has_adapter_package(repo)
        or _has_adapter_named_module(repo)
    )


def load_repos(manifest: Path, only: set[str] | None) -> list[Repo]:
    """Read the ecosystem manifest and return the repos the convention binds.

    The manifest is per-machine and gitignored; its tracked companion is
    ``settings/ecosystem.yaml.example``. Every repository it lists is
    considered, and the ones that could carry an adapter are the ones
    scanned.
    """
    raw = yaml.safe_load(manifest.read_text(encoding="utf-8")) or {}
    repos: list[Repo] = []
    for entry in raw.get("repos", []) or []:
        name = str(entry.get("name") or "")
        if not name:
            continue
        if str(entry.get("status") or "active") == "excluded":
            continue
        if only is not None and name not in only:
            continue
        path_value = entry.get("path")
        if not path_value:
            continue
        package = str(entry.get("package") or name.replace("-", "_"))
        repo = Repo(name=name, package=package, path=Path(str(path_value)))
        if not repo.path.is_dir():
            continue
        if has_adapter_surface(repo):
            repos.append(repo)
    return repos


def entry_points(repo: Repo) -> dict[str, str]:
    """Return the ``oneiric.adapters`` entry points declared by a repo."""
    pyproject = repo.path / "pyproject.toml"
    if not pyproject.is_file():
        return {}
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError, OSError:
        return {}
    project = data.get("project", {})
    groups = project.get("entry-points", {}) or {}
    group = groups.get(ENTRY_POINT_GROUP, {}) or {}
    return {str(k): str(v) for k, v in group.items()}


def iter_adapter_candidates(repo: Repo, entries: dict[str, str]) -> list[Path]:
    """Walk a repo for Python files that could possibly be an adapter.

    Two filters keep this inside the audit script's 60-second budget. The
    walk prunes vendored directories in place -- ``Path.rglob`` descends into
    ``.venv`` and filters afterwards, which is what turns a one-second walk
    into a two-minute one. And only files whose name mentions "adapter",
    that sit inside an ``adapters/`` directory, or that an entry point
    names are read at all; the rest of the tree is never opened.
    """
    candidates: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(repo.path):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for filename in filenames:
            if not filename.endswith(".py"):
                continue
            path = Path(dirpath) / filename
            rel = path.relative_to(repo.path).as_posix()
            if (
                _ADAPTER_IN_NAME.search(filename)
                or "/adapters/" in f"/{rel}"
                or rel in _entry_point_modules(entries)
            ):
                candidates.append(path)
    return candidates


def _entry_point_modules(entries: dict[str, str]) -> set[str]:
    """Return the repo-relative module paths named by the entry points."""
    return {
        target.split(":", 1)[0].replace(".", "/") + ".py" for target in entries.values()
    }


def _metadata_owner_class(source: str) -> str | None:
    """Return the name of the class that owns the ``AdapterMetadata``.

    The metadata is a class attribute, so the owning class is the last
    ``class`` declaration before the ``AdapterMetadata(`` call.
    """
    metadata_at = _ADAPTER_METADATA_RE.search(source)
    if metadata_at is None:
        return None
    owner: str | None = None
    for match in _CLASS_RE.finditer(source):
        if match.start() > metadata_at.start():
            break
        owner = match.group(1)
    return owner


def classify(repo: Repo, path: Path, entries: dict[str, str]) -> Module | None:
    """Classify one module against the convention, or return None if unrelated."""
    rel = path.relative_to(repo.path).as_posix()
    stem = path.name
    source = path.read_text(encoding="utf-8", errors="replace")

    has_metadata = bool(_ADAPTER_METADATA_RE.search(source))
    provider: str | None = None
    registered = False

    for entry_provider, target in entries.items():
        module_path = target.split(":", 1)[0]
        if module_path.replace(".", "/") + ".py" == rel:
            registered = True
            provider = entry_provider
            break

    category_match = _CATEGORY_RE.search(source)
    category = category_match.group(1) if category_match is not None else None

    if not registered and repo.package == SUBSTRATE_PACKAGE and has_metadata:
        # The substrate registers its own adapters; there is no entry point
        # to find them in.
        registered = True
    if provider is None:
        provider_match = _PROVIDER_RE.search(source)
        if provider_match is not None:
            provider = provider_match.group(1)

    in_adapters_dir = "/adapters/" in f"/{rel}"
    named_adapter = bool(_ADAPTER_IN_NAME.search(stem))

    if not (registered or has_metadata or in_adapters_dir or named_adapter):
        return None

    module = Module(
        repo=repo.name,
        rel_path=rel,
        package=repo.package,
        category=category,
        provider=provider,
        registered=registered,
        has_metadata=has_metadata,
        class_name=_metadata_owner_class(source),
        exempt=EXEMPTION_RE.search(source) is not None,
    )
    check_convention(module, in_adapters_dir, named_adapter)
    return module


def check_convention(
    module: Module,
    in_adapters_dir: bool,
    named_adapter: bool,
) -> None:
    """Apply rules R1-R6 to a classified module."""
    if module.is_test:
        # A test is named after the thing it exercises. Its own shape is
        # not the convention's business; whether its *name* follows its
        # subject's rename is decided in a second pass, once the subjects
        # are known.
        return

    if module.registered or module.has_metadata:
        if not module.canonical_depth:
            module.violations.append("R1")
        if module.class_name is not None and not module.class_name.endswith("Adapter"):
            module.violations.append("R3")
        parts = module.rel_path.split("/")
        if module.category and len(parts) >= 2 and parts[-2] != module.category:
            module.violations.append("R6")
        return

    # A module that neither registers nor declares metadata is checked on
    # two independent axes: where it sits (R2) and what it is called (R4).
    # A module can fail both -- ``session_buddy/adapters/
    # knowledge_graph_adapter.py`` is at the wrong depth *and* borrows the
    # word -- and it needs both findings, because the two fixes are
    # different renames.
    if (
        in_adapters_dir
        and not module.canonical_depth
        and not module.is_contract
        and not module.is_package_marker
    ):
        module.violations.append("R2")
    if (
        named_adapter
        and not module.is_contract
        and not module.has_metadata
        and not module.exempt
    ):
        module.violations.append("R4")


def flag_tests_following_their_subject(modules: list[Module]) -> None:
    """Flag a test whose subject is flagged.

    A test is named after the thing it exercises. If the subject is a
    registered adapter, the test keeps the word -- ``test_arangodb_adapter``
    tests a real adapter and is named correctly. If the subject is being
    renamed, the test is renamed with it.

    A test whose subject cannot be identified by name is not a finding; it
    is a review item, and the caller decides.
    """
    flagged_stems = {
        Path(m.rel_path).stem
        for m in modules
        if not m.is_test and ("R4" in m.violations or "R2" in m.violations)
    }
    for module in modules:
        if not module.is_test or module.exempt:
            continue
        stem = Path(module.rel_path).stem
        subject = stem.removeprefix("test_")
        if subject in flagged_stems and "R4" not in module.violations:
            module.violations.append("R4")


def tests_needing_review(modules: list[Module]) -> list[str]:
    """Tests that carry the word but whose subject cannot be identified."""
    review: list[str] = []
    for module in modules:
        if not module.is_test or module.exempt:
            continue
        if "adapter" not in module.rel_path.lower():
            continue
        if "R4" in module.violations:
            continue
        review.append(module.rel_path)
    return sorted(review)


def flag_unclaimed_adapter_dirs(modules: list[Module]) -> None:
    """Flag category directories under ``adapters/`` that register nothing.

    A category directory legitimately holds both an adapter and its private
    helpers (``vector/hot_store.py`` beside ``vector/agentdb.py``). What it
    may not do is claim the adapter path and register nothing: that is a
    directory called "adapters" whose contents are templates, schemas or
    language backends. The rule is therefore a property of the *directory*,
    not of any one module in it.
    """
    registered_dirs = {
        "/".join(m.rel_path.split("/")[:3]) for m in modules if m.registered
    }
    for module in modules:
        if module.registered or module.is_contract or module.is_package_marker:
            continue
        if not module.canonical_depth:
            continue
        directory = "/".join(module.rel_path.split("/")[:3])
        if directory not in registered_dirs:
            module.violations.append("R7")


def main(argv: list[str] | None = None) -> int:
    """Audit the fleet and print the inventory and violations."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--repos", default="", help="comma-separated repo names")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--json", action="store_true", help="emit JSON, not a table")
    args = parser.parse_args(argv)

    if not args.manifest.is_file():
        print(
            f"the ecosystem manifest is not present: {args.manifest}\n"
            "it is per-machine and gitignored; copy settings/ecosystem.yaml.example "
            "to settings/ecosystem.yaml to run this audit",
            file=sys.stderr,
        )
        return 2

    only = {r.strip() for r in args.repos.split(",") if r.strip()} or None
    repos = load_repos(args.manifest, only)
    if not repos:
        scope = f" (filtered to {sorted(only)})" if only else ""
        print(
            f"no repository with an adapter surface was found in "
            f"{args.manifest}{scope} -- there is nothing to audit",
            file=sys.stderr,
        )
        return 2

    modules: list[Module] = []
    missing_entry_points: list[str] = []

    for repo in repos:
        if not repo.path.is_dir():
            continue
        if not (repo.path / "pyproject.toml").is_file():
            continue
        entries = entry_points(repo)
        for provider, target in entries.items():
            module_path = target.split(":", 1)[0].replace(".", "/") + ".py"
            if not (repo.path / module_path).is_file():
                missing_entry_points.append(f"{repo.name}: {provider} -> {module_path}")
        for path in iter_adapter_candidates(repo, entries):
            module = classify(repo, path, entries)
            if module is not None:
                modules.append(module)
        repo_modules = [m for m in modules if m.repo == repo.name]
        flag_unclaimed_adapter_dirs(repo_modules)
        flag_tests_following_their_subject(repo_modules)

    violations = [m for m in modules if m.violations]

    if args.json:
        payload = {
            "repos_audited": len(repos),
            "adapter_shaped_modules": len(modules),
            "registered": sum(1 for m in modules if m.registered),
            "violations": len(violations),
            "by_rule": {
                rule: sum(1 for m in violations if rule in m.violations)
                for rule in ("R1", "R2", "R3", "R4", "R6", "R7")
            },
            "dangling_entry_points": missing_entry_points,
            "tests_needing_review": tests_needing_review(modules),
            "modules": [
                {
                    "repo": m.repo,
                    "path": m.rel_path,
                    "category": m.category,
                    "provider": m.provider,
                    "registered": m.registered,
                    "class_name": m.class_name,
                    "violations": m.violations,
                }
                for m in sorted(modules, key=lambda m: (m.repo, m.rel_path))
            ],
        }
        print(json.dumps(payload, indent=2))
        return 1 if violations or missing_entry_points else 0

    for entry in missing_entry_points:
        print(f"R5  {entry}")

    print()
    print("| Repo | Path | Category | Provider | Class | Registered | Verdict |")
    print("|---|---|---|---|---|---|---|")
    for module in sorted(modules, key=lambda m: (m.repo, m.rel_path)):
        verdict = ",".join(module.violations) if module.violations else "ok"
        print(
            f"| {module.repo} | `{module.rel_path}` | "
            f"{module.category or '-'} | {module.provider or '-'} | "
            f"{module.class_name or '-'} | "
            f"{'yes' if module.registered else 'no'} | {verdict} |"
        )

    print()
    print(f"repos audited: {len(repos)}")
    print(f"adapter-shaped modules: {len(modules)}")
    print(f"registered in oneiric.adapters: {sum(1 for m in modules if m.registered)}")
    print(f"violations: {len(violations)}")
    for rule in ("R1", "R2", "R3", "R4", "R6", "R7"):
        count = sum(1 for m in violations if rule in m.violations)
        print(f"  {rule}: {count}")

    if args.report_only:
        return 0
    return 1 if violations or missing_entry_points else 0


if __name__ == "__main__":
    sys.exit(main())
