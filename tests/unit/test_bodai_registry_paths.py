"""Guard: the published Bodai registry must never leak a machine's paths.

``BODAI_REPO_REGISTRY.md`` is tracked in a *public* repository, so an
absolute path in it discloses the operator's account name and local
directory layout to anyone who clones the repo. The registry therefore
publishes paths relative to a "projects root" and declares how a consumer
resolves that root back to a directory.

These tests cover the generator's root inference and relative rendering,
plus the guarantee that the committed artifact contains no absolute path.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = REPO_ROOT / "BODAI_REPO_REGISTRY.md"
GENERATOR_PATH = REPO_ROOT / "scripts" / "regen_bodai_registry.py"
TRACKED_OVERLAY_PATH = REPO_ROOT / "settings" / "registry_metadata.yaml"
LOCAL_OVERLAY_EXAMPLE_PATH = (
    REPO_ROOT / "settings" / "registry_metadata.local.yaml.example"
)

# The schema the generator actually reads. A key outside these sets has no
# consumer and belongs deleted, not annotated (plan §4.4).
TOP_LEVEL_KEYS = frozenset({"repos", "excluded_repos", "archived_repos"})
REPO_FIELDS = frozenset(
    {
        "phase",
        "provenance",
        "fastmcp_pin",
        "fastmcp_pin_as_of",
        "registry_notes",
    }
)
EXCLUDED_REPO_FIELDS = frozenset(
    {"exclusion_reason", "removed_from_ecosystem_yaml", "archive_path"}
)
ARCHIVED_REPO_FIELDS = frozenset({"archive_path", "archived_on", "exclusion_reason"})


def _load_generator() -> ModuleType:
    """Import the generator script by path.

    It lives in ``scripts/`` rather than the package, so it is not
    importable as a module -- but it is deliberately dependency-light
    (stdlib plus PyYAML) so it stays runnable standalone.
    """
    spec = importlib.util.spec_from_file_location(
        "regen_bodai_registry", GENERATOR_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def generator() -> ModuleType:
    return _load_generator()


class TestProjectsRootInference:
    """The root comes from the catalog's geometry, not from configuration."""

    def test_infers_the_shared_parent(self, generator: ModuleType) -> None:
        paths = [
            "/Users/someone/Projects/oneiric",
            "/Users/someone/Projects/akosha",
            "/Users/someone/Projects/crackerjack",
        ]

        root = generator.infer_projects_root(paths)

        assert root == Path("/Users/someone/Projects")

    def test_a_stray_repo_does_not_drag_the_root_upwards(
        self, generator: ModuleType
    ) -> None:
        """The *mode* of the parents wins, not the common ancestor.

        One repo kept elsewhere must not pull the root up to the home
        directory -- the rendered relative paths would then re-disclose
        the account name.
        """
        paths = [
            "/Users/someone/Projects/oneiric",
            "/Users/someone/Projects/akosha",
            "/Users/someone/Projects/crackerjack",
            "/Users/someone/elsewhere/stray",
        ]

        root = generator.infer_projects_root(paths)

        assert root == Path("/Users/someone/Projects")

    def test_empty_input_has_no_root(self, generator: ModuleType) -> None:
        assert generator.infer_projects_root([]) is None


class TestRelativeRendering:
    """Rows render relative to the root; anything else leaks nothing."""

    def test_renders_relative_to_the_root(self, generator: ModuleType) -> None:
        root = Path("/Users/someone/Projects")

        rendered = generator.render_repo_path("/Users/someone/Projects/oneiric", root)

        assert rendered == "oneiric/"

    def test_renders_nested_paths(self, generator: ModuleType) -> None:
        root = Path("/Users/someone/Projects")

        rendered = generator.render_repo_path(
            "/Users/someone/Projects/ARCHIVED/old-repo", root
        )

        assert rendered == "ARCHIVED/old-repo/"

    def test_out_of_root_repo_falls_back_to_its_name(
        self, generator: ModuleType
    ) -> None:
        """A repo outside the root must not drag the layout in with it."""
        root = Path("/Users/someone/Projects")

        rendered = generator.render_repo_path("/elsewhere/stray", root)

        assert rendered == "stray/"
        assert "/Users" not in rendered


class TestPublishedArtifact:
    """The committed registry is the thing that actually gets published."""

    def test_registry_contains_no_absolute_path(self) -> None:
        text = REGISTRY_PATH.read_text(encoding="utf-8")

        assert "/Users/" not in text, (
            "BODAI_REPO_REGISTRY.md is published in a public repository; an "
            "absolute path discloses the operator's account name."
        )

    def test_registry_declares_the_resolution_rule(self) -> None:
        """A consumer must be able to resolve a row without guessing."""
        text = REGISTRY_PATH.read_text(encoding="utf-8")

        assert "## Path resolution" in text
        assert "BODAI_PROJECTS_ROOT" in text

    def test_registry_path_cells_are_relative(self) -> None:
        """Every Path cell in the catalog tables is root-relative."""
        text = REGISTRY_PATH.read_text(encoding="utf-8")
        section = ""
        for line in text.splitlines():
            if line.startswith("#"):
                section = line.strip("# ").lower()
                continue
            if not line.startswith("|"):
                continue
            cells = [c.strip() for c in line.split("|")]
            if len(cells) < 3 or cells[1].lower() == "repo":
                continue
            path_cell = cells[2].strip("`")
            if not path_cell or path_cell == "n/a":
                continue
            if "archived" in section:
                continue
            assert not path_cell.startswith("/"), (
                f"absolute path in the registry catalog: {path_cell!r}"
            )


class TestPrivateComponents:
    """A repo marked private must not reach the published registry.

    The registry doc is tracked in a *public* repository, so a proprietary
    component's name and role are not public information. A visibility
    marker in the catalog must remove the repo from every section of the
    rendered document, not move it to another one.
    """

    @staticmethod
    def _catalog(tmp_path: Path) -> tuple[Path, Path]:
        eco = tmp_path / "ecosystem.yaml"
        eco.write_text(
            "repos:\n"
            "  - name: public-app\n"
            "    path: /Users/someone/Projects/public-app\n"
            "    role: tool\n"
            "    status: active\n"
            "  - name: secret-app\n"
            "    path: /Users/someone/Projects/secret-app\n"
            "    role: tool\n"
            "    status: active\n"
            "    visibility: private\n"
        )
        overlay = tmp_path / "registry_metadata.yaml"
        overlay.write_text("repos: {}\n")
        return eco, overlay

    def test_private_repo_is_filtered_out_of_the_active_set(
        self, generator: ModuleType, tmp_path: Path
    ) -> None:
        eco, _ = self._catalog(tmp_path)

        kept = generator.filter_active(generator.load_yaml(eco)["repos"], ())

        assert [r["name"] for r in kept] == ["public-app"]

    def test_private_component_never_reaches_the_rendered_registry(
        self, generator: ModuleType, tmp_path: Path
    ) -> None:
        eco, overlay = self._catalog(tmp_path)

        content = generator.generate(eco, overlay, None)

        assert "public-app" in content
        assert "secret-app" not in content

    def test_private_component_stays_out_of_the_excluded_section(
        self, generator: ModuleType, tmp_path: Path
    ) -> None:
        """A private repo that was later excluded is still private.

        The Excluded section is rendered straight from the overlay, so
        without an explicit filter the name lands in the published
        document through a different door.
        """
        eco, overlay = self._catalog(tmp_path)
        overlay.write_text(
            "repos: {}\n"
            "excluded_repos:\n"
            "  secret-app:\n"
            "    exclusion_reason: dropped from the fleet\n"
        )

        content = generator.generate(eco, overlay, None)

        assert "secret-app" not in content

    def test_private_component_stays_out_of_the_archived_section(
        self, generator: ModuleType, tmp_path: Path
    ) -> None:
        """A private repo that was later archived is still private."""
        eco, overlay = self._catalog(tmp_path)
        overlay.write_text(
            "repos: {}\n"
            "archived_repos:\n"
            "  secret-app:\n"
            "    archive_path: /Users/someone/Projects/ARCHIVED/secret-app\n"
        )

        content = generator.generate(eco, overlay, None)

        assert "secret-app" not in content
        assert "Deprecated/Archived: 0" in content

    def test_the_visibility_marker_is_matched_regardless_of_case(
        self, generator: ModuleType, tmp_path: Path
    ) -> None:
        """A marker written ``Private`` withholds the same way.

        The comparison used to be exact, so the withholding was a
        spelling convention rather than a rule.
        """
        eco = tmp_path / "ecosystem.yaml"
        eco.write_text(
            "repos:\n"
            "  - name: public-app\n"
            "    path: /Users/someone/Projects/public-app\n"
            "    role: tool\n"
            "    status: active\n"
            "  - name: secret-app\n"
            "    path: /Users/someone/Projects/secret-app\n"
            "    role: tool\n"
            "    status: active\n"
            "    visibility: Private\n"
        )
        overlay = tmp_path / "registry_metadata.yaml"
        overlay.write_text("repos: {}\n")

        content = generator.generate(eco, overlay, None)

        assert "public-app" in content
        assert "secret-app" not in content


@pytest.mark.req(["REQ-DEAD-001"])
class TestTrackedOverlaySchema:
    """The tracked overlay carries only keys the generator reads.

    Without this pin, dead keys (``version``, ``schema``, ``last_updated``,
    ``sources``, ``phase_order``, ``requires_python_pin``) crept in and sat
    unread for months. A new top-level or per-repo key must either gain a
    reader here or be deleted.
    """

    def test_top_level_keys_are_the_live_schema(self, generator: ModuleType) -> None:
        overlay = generator.load_yaml(TRACKED_OVERLAY_PATH)

        assert set(overlay) == TOP_LEVEL_KEYS

    def test_repo_entries_use_only_live_fields(self, generator: ModuleType) -> None:
        overlay = generator.load_yaml(TRACKED_OVERLAY_PATH)

        for name, spec in (overlay.get("repos") or {}).items():
            unknown = set(spec or {}) - REPO_FIELDS
            assert not unknown, f"{name}: unknown overlay fields {sorted(unknown)}"

    def test_excluded_entries_use_only_known_fields(
        self, generator: ModuleType
    ) -> None:
        overlay = generator.load_yaml(TRACKED_OVERLAY_PATH)

        for name, spec in (overlay.get("excluded_repos") or {}).items():
            unknown = set(spec or {}) - EXCLUDED_REPO_FIELDS
            assert not unknown, f"{name}: unknown excluded fields {sorted(unknown)}"

    def test_archived_entries_use_only_known_fields(
        self, generator: ModuleType
    ) -> None:
        overlay = generator.load_yaml(TRACKED_OVERLAY_PATH)

        for name, spec in (overlay.get("archived_repos") or {}).items():
            unknown = set(spec or {}) - ARCHIVED_REPO_FIELDS
            assert not unknown, f"{name}: unknown archived fields {sorted(unknown)}"

    def test_local_overlay_example_matches_the_schema(
        self, generator: ModuleType
    ) -> None:
        example = generator.load_yaml(LOCAL_OVERLAY_EXAMPLE_PATH)

        assert set(example) <= TOP_LEVEL_KEYS
