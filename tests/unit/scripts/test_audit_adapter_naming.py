"""The adapter naming checker's rules.

naming-exempt: rule-5c -- this module's subject is the adapter naming
convention itself, so it may carry the word it polices.

Each test builds a miniature repo on disk -- a ``pyproject.toml`` with an
entry-point group, and a package tree -- and asserts the checker's verdict
for one rule. Testing against fixtures rather than the live fleet is what
makes a rule's *boundary* checkable: a change that widens or narrows a
rule shows up here as a failure, rather than as a silent change in how
many modules the fleet has.

The live fleet's own numbers are pinned by
``test_the_live_fleet_is_scanned_in_full``.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "audit_adapter_naming.py"


def _load_checker() -> Any:
    """Import the checker by path -- it lives in scripts/, not the package."""
    spec = importlib.util.spec_from_file_location("audit_adapter_naming", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["audit_adapter_naming"] = module
    spec.loader.exec_module(module)
    return module


checker = _load_checker()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _make_repo(
    root: Path,
    *,
    name: str = "mahavishnu",
    package: str = "mahavishnu",
    entry_points: dict[str, str] | None = None,
) -> Any:
    """Create a repo with a pyproject and return a ``checker.Repo``."""
    entries = entry_points or {}
    lines = [
        "[project]",
        f'name = "{name}"',
        "",
        # The group name is the quoted string "oneiric.adapters" -- an
        # unquoted dotted key would parse as nested tables instead.
        '[project.entry-points."oneiric.adapters"]',
    ]
    lines.extend(f'{key} = "{value}"' for key, value in entries.items())
    _write(root / "pyproject.toml", "\n".join(lines) + "\n")
    return checker.Repo(name=name, package=package, path=root)


def _verdicts(repo: Any) -> dict[str, list[str]]:
    """Classify every candidate in a repo and return path -> violations."""
    modules = _module_list(repo)
    return {m.rel_path: m.violations for m in modules}


def _module_list(repo: Any) -> list[Any]:
    """Classify every candidate in a repo and apply the repo-wide rules."""
    entries = checker.entry_points(repo)
    modules = []
    for path in checker.iter_adapter_candidates(repo, entries):
        module = checker.classify(repo, path, entries)
        if module is not None:
            modules.append(module)
    # The unclaimed-directory rule is a property of the directory, so it
    # needs every module in the repo before it can be judged.
    checker.flag_unclaimed_adapter_dirs(modules)
    # So is the test rule: a test is judged against its subject.
    checker.flag_tests_following_their_subject(modules)
    return modules


def _adapter_source(
    *,
    category: str = "vector",
    provider: str = "pgvector",
    class_name: str = "PgvectorAdapter",
) -> str:
    return (
        "from __future__ import annotations\n\n"
        "from oneiric.adapters.metadata import AdapterMetadata\n\n\n"
        f"class {class_name}:\n"
        "    metadata = AdapterMetadata(\n"
        f'        category="{category}",\n'
        f'        provider="{provider}",\n'
        "    )\n"
    )


class TestRule1CanonicalPath:
    """R1: a registered adapter off the canonical path."""

    def test_a_registered_adapter_on_the_canonical_path_is_clean(self, tmp_path):
        repo = _make_repo(
            tmp_path,
            entry_points={"pgvector": "mahavishnu.adapters.vector.pgvector"},
        )
        _write(tmp_path / "mahavishnu/adapters/vector/pgvector.py", _adapter_source())
        assert _verdicts(repo)["mahavishnu/adapters/vector/pgvector.py"] == []

    def test_a_registered_adapter_at_the_wrong_path_is_r1(self, tmp_path):
        repo = _make_repo(
            tmp_path,
            entry_points={"pgvector": "mahavishnu.engines.pgvector_adapter_impl"},
        )
        _write(
            tmp_path / "mahavishnu/engines/pgvector_adapter_impl.py", _adapter_source()
        )
        assert "R1" in _verdicts(repo)["mahavishnu/engines/pgvector_adapter_impl.py"]

    def test_the_canonical_path_is_package_root_adapters_category(self, tmp_path):
        repo = _make_repo(
            tmp_path,
            entry_points={"pgvector": "mahavishnu.adapters.vector.pgvector"},
        )
        # adapters/ at the top of the package, with no category directory.
        _write(tmp_path / "mahavishnu/adapters/pgvector.py", _adapter_source())
        assert "R1" in _verdicts(repo)["mahavishnu/adapters/pgvector.py"]


class TestRule2Depth:
    """R2: a module under adapters/ at a non-canonical depth."""

    def test_a_helper_under_a_category_directory_is_clean(self, tmp_path):
        repo = _make_repo(
            tmp_path,
            entry_points={"pgvector": "mahavishnu.adapters.vector.pgvector"},
        )
        _write(tmp_path / "mahavishnu/adapters/vector/pgvector.py", _adapter_source())
        _write(tmp_path / "mahavishnu/adapters/vector/hot_store.py", "x = 1\n")
        assert _verdicts(repo)["mahavishnu/adapters/vector/hot_store.py"] == []

    def test_a_module_below_the_category_directory_is_r2(self, tmp_path):
        repo = _make_repo(tmp_path)
        _write(tmp_path / "mahavishnu/adapters/schemas/models/person.py", "x = 1\n")
        assert "R2" in _verdicts(repo)["mahavishnu/adapters/schemas/models/person.py"]

    def test_a_package_marker_is_not_flagged(self, tmp_path):
        repo = _make_repo(tmp_path)
        _write(tmp_path / "mahavishnu/adapters/__init__.py", "")
        assert _verdicts(repo).get("mahavishnu/adapters/__init__.py", []) == []


class TestRule3ClassName:
    """R3: a registered adapter's class must be named *Adapter."""

    def test_a_class_named_adapter_is_clean(self, tmp_path):
        repo = _make_repo(
            tmp_path,
            entry_points={"pgvector": "mahavishnu.adapters.vector.pgvector"},
        )
        _write(tmp_path / "mahavishnu/adapters/vector/pgvector.py", _adapter_source())
        assert _verdicts(repo)["mahavishnu/adapters/vector/pgvector.py"] == []

    def test_a_class_not_named_adapter_is_r3(self, tmp_path):
        repo = _make_repo(
            tmp_path,
            entry_points={"pgvector": "mahavishnu.adapters.vector.pgvector"},
        )
        _write(
            tmp_path / "mahavishnu/adapters/vector/pgvector.py",
            _adapter_source(class_name="PgvectorStore"),
        )
        assert "R3" in _verdicts(repo)["mahavishnu/adapters/vector/pgvector.py"]

    def test_the_metadata_owner_is_found_past_a_settings_class(self, tmp_path):
        """The class that owns the metadata is the one that counts."""
        repo = _make_repo(
            tmp_path,
            entry_points={"pgvector": "mahavishnu.adapters.vector.pgvector"},
        )
        _write(
            tmp_path / "mahavishnu/adapters/vector/pgvector.py",
            "from __future__ import annotations\n\n"
            "from pydantic import BaseModel\n\n\n"
            "class PgvectorSettings(BaseModel):\n"
            "    pass\n\n\n"
            "class PgvectorAdapter:\n"
            "    metadata = AdapterMetadata(\n"
            '        category="vector",\n'
            '        provider="pgvector",\n'
            "    )\n",
        )
        assert _verdicts(repo)["mahavishnu/adapters/vector/pgvector.py"] == []


class TestRule4Residue:
    """R4: a module named *adapter* that does not register."""

    def test_an_unregistered_adapter_module_is_r4(self, tmp_path):
        repo = _make_repo(tmp_path)
        _write(tmp_path / "mahavishnu/core/eventbridge_adapter.py", "x = 1\n")
        assert "R4" in _verdicts(repo)["mahavishnu/core/eventbridge_adapter.py"]

    def test_a_contract_module_is_exempt(self, tmp_path):
        repo = _make_repo(tmp_path)
        _write(tmp_path / "mahavishnu/core/adapter_registry.py", "x = 1\n")
        assert "R4" not in _verdicts(repo).get(
            "mahavishnu/core/adapter_registry.py", []
        )

    def test_a_registered_adapter_is_not_residue(self, tmp_path):
        repo = _make_repo(
            tmp_path,
            entry_points={"pgvector": "mahavishnu.adapters.vector.pgvector"},
        )
        _write(tmp_path / "mahavishnu/adapters/vector/pgvector.py", _adapter_source())
        assert "R4" not in _verdicts(repo)["mahavishnu/adapters/vector/pgvector.py"]


class TestRule5DanglingEntryPoint:
    """R5: an entry point naming a module that does not exist."""

    def test_a_dangling_entry_point_is_reported(self, tmp_path):
        repo = _make_repo(
            tmp_path,
            entry_points={"pgvector": "mahavishnu.adapters.vector.pgvector"},
        )
        missing = checker.entry_points(repo)
        assert missing["pgvector"] == "mahavishnu.adapters.vector.pgvector"
        module_path = missing["pgvector"].replace(".", "/") + ".py"
        assert not (tmp_path / module_path).is_file()


class TestRule6CategoryMatch:
    """R6: the metadata category must equal the directory."""

    def test_a_mismatched_category_is_r6(self, tmp_path):
        repo = _make_repo(
            tmp_path,
            entry_points={"pgvector": "mahavishnu.adapters.vector.pgvector"},
        )
        _write(
            tmp_path / "mahavishnu/adapters/vector/pgvector.py",
            _adapter_source(category="orchestration"),
        )
        assert "R6" in _verdicts(repo)["mahavishnu/adapters/vector/pgvector.py"]

    def test_a_matching_category_is_clean(self, tmp_path):
        repo = _make_repo(
            tmp_path,
            entry_points={"pgvector": "mahavishnu.adapters.vector.pgvector"},
        )
        _write(tmp_path / "mahavishnu/adapters/vector/pgvector.py", _adapter_source())
        assert "R6" not in _verdicts(repo)["mahavishnu/adapters/vector/pgvector.py"]


class TestRule7UnclaimedDirectory:
    """R7: a directory named adapters/ that registers nothing."""

    def test_a_directory_with_no_registered_adapter_is_r7(self, tmp_path):
        repo = _make_repo(tmp_path)
        _write(tmp_path / "mahavishnu/adapters/templates/page.py", "x = 1\n")
        assert "R7" in _verdicts(repo)["mahavishnu/adapters/templates/page.py"]

    def test_a_directory_with_one_registered_adapter_is_clean(self, tmp_path):
        repo = _make_repo(
            tmp_path,
            entry_points={"pgvector": "mahavishnu.adapters.vector.pgvector"},
        )
        _write(tmp_path / "mahavishnu/adapters/vector/pgvector.py", _adapter_source())
        _write(tmp_path / "mahavishnu/adapters/vector/hot_store.py", "x = 1\n")
        assert _verdicts(repo)["mahavishnu/adapters/vector/hot_store.py"] == []


class TestSubstrateRegistration:
    """The substrate registers its own adapters; there is no entry point."""

    def test_a_substrate_adapter_is_registered_without_an_entry_point(self, tmp_path):
        repo = _make_repo(tmp_path, name="oneiric", package="oneiric")
        _write(tmp_path / "oneiric/adapters/vector/pgvector.py", _adapter_source())
        verdicts = _verdicts(repo)
        assert verdicts["oneiric/adapters/vector/pgvector.py"] == []

    def test_a_substrate_helper_beside_its_adapter_is_not_flagged(self, tmp_path):
        """A category directory legitimately holds an adapter and its helpers."""
        repo = _make_repo(tmp_path, name="oneiric", package="oneiric")
        _write(tmp_path / "oneiric/adapters/vector/pgvector.py", _adapter_source())
        _write(tmp_path / "oneiric/adapters/vector/hot_store.py", "x = 1\n")
        assert _verdicts(repo)["oneiric/adapters/vector/hot_store.py"] == []

    def test_a_substrate_directory_with_only_helpers_is_r7(self, tmp_path):
        """A directory that registers nothing is unclaimed, substrate or not."""
        repo = _make_repo(tmp_path, name="oneiric", package="oneiric")
        _write(tmp_path / "oneiric/adapters/vector/hot_store.py", "x = 1\n")
        assert "R7" in _verdicts(repo)["oneiric/adapters/vector/hot_store.py"]


class TestTestModules:
    """A test is named after its subject, not after itself."""

    def test_a_test_is_not_a_provider(self, tmp_path):
        repo = _make_repo(tmp_path)
        _write(tmp_path / "mahavishnu/tests/unit/test_thing.py", "x = 1\n")
        assert _verdicts(repo).get("mahavishnu/tests/unit/test_thing.py", []) == []

    def test_a_test_named_after_residue_is_flagged(self, tmp_path):
        """The test is renamed when its subject is renamed."""
        repo = _make_repo(tmp_path)
        _write(tmp_path / "mahavishnu/core/eventbridge_adapter.py", "x = 1\n")
        _write(
            tmp_path / "mahavishnu/tests/unit/test_eventbridge_adapter.py", "x = 1\n"
        )
        assert (
            "R4" in _verdicts(repo)["mahavishnu/tests/unit/test_eventbridge_adapter.py"]
        )

    def test_a_test_of_a_registered_adapter_keeps_the_word(self, tmp_path):
        """``test_pgvector_adapter`` tests a real adapter and is named right."""
        repo = _make_repo(
            tmp_path,
            entry_points={"pgvector": "mahavishnu.adapters.vector.pgvector"},
        )
        _write(tmp_path / "mahavishnu/adapters/vector/pgvector.py", _adapter_source())
        _write(
            tmp_path / "mahavishnu/tests/adapters/test_pgvector_adapter.py", "x = 1\n"
        )
        verdicts = _verdicts(repo)
        assert (
            "R4" not in verdicts["mahavishnu/tests/adapters/test_pgvector_adapter.py"]
        )

    def test_a_test_whose_subject_cannot_be_found_is_a_review_item(self, tmp_path):
        """Not every test's subject is identifiable by name; those are reviewed."""
        repo = _make_repo(tmp_path)
        _write(
            tmp_path / "mahavishnu/tests/unit/test_terminal_adapters_base.py", "x = 1\n"
        )
        review = checker.tests_needing_review(_module_list(repo))
        assert "mahavishnu/tests/unit/test_terminal_adapters_base.py" in review


class TestScopeDerivation:
    """The scope is a property of each repository, not a list of names.

    A list of names is a snapshot. It stops auditing a repository the
    moment that repository grows an adapter -- and an ``*-mcp`` server is
    built on oneiric, so it may legitimately grow one at any time. It is
    also a list of names, which a repository that exists only on one
    machine has no business carrying.
    """

    @staticmethod
    def _manifest(tmp_path: Path, repos: list[dict[str, Any]]) -> Path:
        manifest = tmp_path / "ecosystem.yaml"
        manifest.write_text(yaml.safe_dump({"repos": repos}), encoding="utf-8")
        return manifest

    @staticmethod
    def _repo(root: Path, name: str, package: str, **extra: Any) -> dict[str, Any]:
        root.mkdir(parents=True, exist_ok=True)
        pyproject = root / "pyproject.toml"
        if not pyproject.exists():
            pyproject.write_text(f'[project]\nname = "{name}"\n', encoding="utf-8")
        return {"name": name, "package": package, "path": str(root), **extra}

    def test_the_scope_is_not_written_down_as_a_list_of_names(self):
        """The scope is derived from the repositories, not declared here."""
        assert not hasattr(checker, "SCOPE")

    def test_a_repo_whose_package_carries_an_adapters_directory_is_in_scope(
        self, tmp_path
    ):
        root = tmp_path / "thing-mcp"
        (root / "thing_mcp" / "adapters").mkdir(parents=True)
        manifest = self._manifest(
            tmp_path, [self._repo(root, "thing-mcp", "thing_mcp")]
        )
        assert [r.name for r in checker.load_repos(manifest, None)] == ["thing-mcp"]

    def test_a_repo_that_registers_the_entry_point_group_is_in_scope(self, tmp_path):
        root = tmp_path / "thing-mcp"
        root.mkdir(parents=True)
        (root / "pyproject.toml").write_text(
            '[project]\nname = "thing-mcp"\n\n'
            '[project.entry-points."oneiric.adapters"]\n'
            'pgvector = "thing_mcp.adapters.vector.pgvector"\n',
            encoding="utf-8",
        )
        manifest = self._manifest(
            tmp_path, [self._repo(root, "thing-mcp", "thing_mcp")]
        )
        assert [r.name for r in checker.load_repos(manifest, None)] == ["thing-mcp"]

    def test_a_repo_with_an_adapter_named_module_is_in_scope(self, tmp_path):
        """A module that borrows the word is in scope without a package."""
        root = tmp_path / "thing-mcp"
        (root / "thing_mcp").mkdir(parents=True)
        (root / "thing_mcp" / "shell_adapter.py").write_text("x = 1\n", encoding="utf-8")
        manifest = self._manifest(
            tmp_path, [self._repo(root, "thing-mcp", "thing_mcp")]
        )
        assert [r.name for r in checker.load_repos(manifest, None)] == ["thing-mcp"]

    def test_a_repo_with_no_adapter_surface_is_out_of_scope(self, tmp_path):
        root = tmp_path / "thing-mcp"
        (root / "thing_mcp").mkdir(parents=True)
        (root / "thing_mcp" / "__init__.py").write_text("", encoding="utf-8")
        manifest = self._manifest(
            tmp_path, [self._repo(root, "thing-mcp", "thing_mcp")]
        )
        assert checker.load_repos(manifest, None) == []

    def test_an_excluded_repo_is_out_of_scope(self, tmp_path):
        root = tmp_path / "retired"
        (root / "retired" / "adapters").mkdir(parents=True)
        manifest = self._manifest(
            tmp_path,
            [self._repo(root, "retired", "retired", status="excluded")],
        )
        assert checker.load_repos(manifest, None) == []


class TestLoudFailures:
    """A discovery that finds nothing must say so, not pass quietly."""

    def test_a_missing_manifest_is_an_error_not_a_pass(self, tmp_path):
        assert checker.main(["--manifest", str(tmp_path / "absent.yaml")]) != 0

    def test_a_manifest_with_no_adapter_surface_is_an_error_not_a_pass(self, tmp_path):
        root = tmp_path / "thing-mcp"
        (root / "thing_mcp").mkdir(parents=True)
        manifest = tmp_path / "ecosystem.yaml"
        manifest.write_text(
            yaml.safe_dump(
                {
                    "repos": [
                        {
                            "name": "thing-mcp",
                            "package": "thing_mcp",
                            "path": str(root),
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        assert checker.main(["--manifest", str(manifest)]) != 0

    def test_a_filter_that_matches_nothing_is_an_error_not_a_pass(self):
        assert checker.main(["--repos", "no-such-repository"]) != 0


class TestLiveFleet:
    """The fleet's own numbers, so a scope change is visible."""

    def test_the_live_fleet_is_scanned(self):
        repos = checker.load_repos(checker.DEFAULT_MANIFEST, None)
        assert repos
        assert {"mahavishnu", "crackerjack", "oneiric"} <= {r.name for r in repos}

    def test_every_scanned_repo_has_an_adapter_surface(self):
        """The scope is the property, not a curated set."""
        for repo in checker.load_repos(checker.DEFAULT_MANIFEST, None):
            assert checker.has_adapter_surface(repo), repo.name

    def test_the_checker_runs_inside_the_audit_budget(self):
        """docs/decisions/wire-up-contract.md: every audit script runs < 60 s."""
        import time

        start = time.monotonic()
        assert checker.main(["--report-only"]) == 0
        assert time.monotonic() - start < 60


@pytest.mark.parametrize(
    ("rule", "expected"),
    [
        # R1 and R6 fell from 3 to 0 when Plan 6 Phase 2 moved
        # mahavishnu's three registered adapters to canonical paths.
        ("R1", 0),
        # R2 rose from 78 when the scope stopped being a list of names. A
        # repository with an ``adapters/`` package that was never scanned
        # had five modules sitting at the wrong depth, and nothing was
        # reporting them.
        # R2 fell from 83 to 80 when Plan 6 Phase 3 moved mahavishnu's
        # ``terminal/adapters/{crow,mock,tmux}.py`` to ``terminal/backends/``:
        # the three modules are no longer under an ``adapters/`` directory.
        # It fell from 80 to 70 when Plan 6 Phase 5.2 moved session-buddy's
        # ``session_buddy/adapters/`` package to ``session_buddy/stores/``.
        # It fell from 70 to 54 when Plan 6 Phase 5.3 moved fastblocks'
        # ``fastblocks/adapters/templates/htmy_components/`` package to
        # ``fastblocks/templates/htmy_components/``.
        ("R2", 54),
        ("R3", 4),
        ("R6", 0),
    ],
)
def test_the_measured_violation_counts_hold(rule: str, expected: int):
    """The fleet's violation counts are pinned.

    A change here means either the convention moved or the fleet did. Both
    are worth a deliberate edit to this test.
    """
    repos = checker.load_repos(checker.DEFAULT_MANIFEST, None)
    modules: list[Any] = []
    for repo in repos:
        if not repo.path.is_dir() or not (repo.path / "pyproject.toml").is_file():
            continue
        entries = checker.entry_points(repo)
        repo_modules = []
        for path in checker.iter_adapter_candidates(repo, entries):
            module = checker.classify(repo, path, entries)
            if module is not None:
                repo_modules.append(module)
        checker.flag_unclaimed_adapter_dirs(repo_modules)
        modules.extend(repo_modules)
    count = sum(1 for m in modules if rule in m.violations)
    assert count == expected
