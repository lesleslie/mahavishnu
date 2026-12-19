"""Tests for the home-asset manifest publisher.

The tracked manifest under ``.pax/home-assets/`` is the source of truth for
the home-scoped operator assets. The publisher copies them to the user's home
and refuses to follow symlinks or delete anything at the target.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

import pytest

from scripts.publish_home_assets import main

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


def _write_manifest(root: Path, assets: list[dict[str, object]]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps({"version": 1, "assets": assets}), encoding="utf-8")
    return manifest


def _tree_asset(
    name: str, source: str, target: str, exclude: list[str] | None = None
) -> dict[str, object]:
    asset: dict[str, object] = {
        "name": name,
        "kind": "tree",
        "source": source,
        "target": target,
    }
    if exclude is not None:
        asset["exclude"] = exclude
    return asset


def _file_asset(name: str, source: str, target: str) -> dict[str, object]:
    return {"name": name, "kind": "file", "source": source, "target": target}


def _run(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, str]:
    code = main(argv)
    return code, capsys.readouterr().out


def _setup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, Path, Path]:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    root = tmp_path / "assets"
    root.mkdir()
    return root, home, tmp_path


def test_check_reports_identical_home_assets(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Matching file and tree assets pass the check with exit 0."""
    root, home, _ = _setup(monkeypatch, tmp_path)
    (root / "AGENTS.md").write_text("instructions\n", encoding="utf-8")
    (root / "skills" / "demo").mkdir(parents=True)
    (root / "skills" / "demo" / "SKILL.md").write_text("skill\n", encoding="utf-8")
    target_skill = home / ".agents" / "skills" / "demo" / "SKILL.md"
    target_skill.parent.mkdir(parents=True)
    target_skill.write_text("skill\n", encoding="utf-8")
    target_agents = home / ".agents" / "AGENTS.md"
    target_agents.parent.mkdir(parents=True, exist_ok=True)
    target_agents.write_text("instructions\n", encoding="utf-8")
    manifest = _write_manifest(
        root,
        [
            _file_asset("global-instructions", "AGENTS.md", "~/.agents/AGENTS.md"),
            _tree_asset("global-skills", "skills", "~/.agents/skills"),
        ],
    )

    code, out = _run(capsys, ["--manifest", str(manifest)])

    assert code == 0
    assert "RESULT: the home assets match the manifest." in out
    assert "    drift:              0" in out


def test_check_reports_drift_and_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A differing target and an absent target both fail the check."""
    root, home, _ = _setup(monkeypatch, tmp_path)
    (root / "skills").mkdir()
    (root / "skills" / "drifted.md").write_text("new\n", encoding="utf-8")
    (root / "skills" / "missing.md").write_text("missing\n", encoding="utf-8")
    target_dir = home / ".agents" / "skills"
    target_dir.mkdir(parents=True)
    (target_dir / "drifted.md").write_text("stale\n", encoding="utf-8")
    manifest = _write_manifest(
        root,
        [_tree_asset("global-skills", "skills", "~/.agents/skills")],
    )

    code, out = _run(capsys, ["--check", "--manifest", str(manifest)])

    assert code == 1
    assert "drift (the target differs from the tracked home assets):" in out
    assert "global-skills: drifted.md" in out
    assert "missing at the target:" in out
    assert "global-skills: missing.md" in out
    assert "RESULT: drift detected against the home assets." in out


def test_publish_copies_assets_and_preserves_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Publishing writes regular copies and keeps executable bits."""
    root, home, _ = _setup(monkeypatch, tmp_path)
    hook = root / "hooks" / "run.sh"
    hook.parent.mkdir()
    hook.write_text("#!/bin/bash\necho hi\n", encoding="utf-8")
    hook.chmod(0o755)
    manifest = _write_manifest(
        root,
        [_tree_asset("pax-hooks", "hooks", "~/.config/pydantic-ai-pax/hooks")],
    )

    code, out = _run(capsys, ["--publish", "--manifest", str(manifest)])

    assert code == 0
    target = home / ".config" / "pydantic-ai-pax" / "hooks" / "run.sh"
    assert target.read_bytes() == hook.read_bytes()
    assert not target.is_symlink()
    assert os.stat(target).st_mode & 0o777 == 0o755
    assert "wrote 1 file(s):" in out


def test_dry_run_reports_without_writing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Dry-run lists the pending write and touches nothing."""
    root, home, _ = _setup(monkeypatch, tmp_path)
    (root / "skills").mkdir()
    (root / "skills" / "alpha.md").write_text("alpha\n", encoding="utf-8")
    manifest = _write_manifest(
        root,
        [_tree_asset("global-skills", "skills", "~/.agents/skills")],
    )

    code, out = _run(capsys, ["--dry-run", "--publish", "--manifest", str(manifest)])

    assert code == 0
    assert "would write 1 file(s) (nothing was written):" in out
    assert not (home / ".agents" / "skills" / "alpha.md").exists()


def test_target_only_file_is_left_alone(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A home file the manifest does not own survives the publish untouched."""
    root, home, _ = _setup(monkeypatch, tmp_path)
    (root / "skills").mkdir()
    (root / "skills" / "owned.md").write_text("owned\n", encoding="utf-8")
    target_dir = home / ".agents" / "skills"
    target_dir.mkdir(parents=True)
    orphan = target_dir / "operator-only.md"
    orphan.write_text("keep me\n", encoding="utf-8")
    manifest = _write_manifest(
        root,
        [_tree_asset("global-skills", "skills", "~/.agents/skills")],
    )

    code, out = _run(capsys, ["--publish", "--manifest", str(manifest)])

    assert code == 0
    assert "target-only (not owned by the manifest" in out
    assert "global-skills: operator-only.md" in out
    assert orphan.read_text(encoding="utf-8") == "keep me\n"


def test_excluded_target_state_is_ignored(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Runtime state matched by an exclude stays untouched and unreported."""
    root, home, _ = _setup(monkeypatch, tmp_path)
    (root / "hooks").mkdir()
    (root / "hooks" / "hooks.json").write_text("{}\n", encoding="utf-8")
    state_file = home / ".config" / "pydantic-ai-pax" / "hooks" / "state" / "stamp"
    state_file.parent.mkdir(parents=True)
    state_file.write_text("runtime\n", encoding="utf-8")
    manifest = _write_manifest(
        root,
        [
            _tree_asset(
                "pax-hooks",
                "hooks",
                "~/.config/pydantic-ai-pax/hooks",
                exclude=["state/**"],
            )
        ],
    )

    code, out = _run(capsys, ["--check", "--manifest", str(manifest)])

    assert code == 1  # hooks.json missing
    assert "state/stamp" not in out
    assert state_file.exists()


def test_source_symlink_is_skipped_and_not_published(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A symlink in the tracked source is never followed or copied."""
    root, home, tmp_path = _setup(monkeypatch, tmp_path)
    (root / "skills").mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET\n", encoding="utf-8")
    (root / "skills" / "evil.md").symlink_to(secret)
    (root / "skills" / "good.md").write_text("good\n", encoding="utf-8")
    manifest = _write_manifest(
        root,
        [_tree_asset("global-skills", "skills", "~/.agents/skills")],
    )

    code, out = _run(capsys, ["--publish", "--manifest", str(manifest)])

    assert code == 0
    assert "unreadable source files" in out
    assert "global-skills: evil.md" in out
    assert not (home / ".agents" / "skills" / "evil.md").exists()
    target = home / ".agents" / "skills" / "good.md"
    assert target.read_text(encoding="utf-8") == "good\n"


def test_target_symlink_is_not_followed_and_is_replaced(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A symlink at the target is reported, never written through, and replaced."""
    root, home, tmp_path = _setup(monkeypatch, tmp_path)
    (root / "skills").mkdir()
    (root / "skills" / "good.md").write_text("good\n", encoding="utf-8")
    secret = tmp_path / "target-secret.txt"
    secret.write_text("TARGET SECRET\n", encoding="utf-8")
    target_dir = home / ".agents" / "skills"
    target_dir.mkdir(parents=True)
    (target_dir / "good.md").symlink_to(secret)
    manifest = _write_manifest(
        root,
        [_tree_asset("global-skills", "skills", "~/.agents/skills")],
    )

    code, out = _run(capsys, ["--publish", "--manifest", str(manifest)])

    assert code == 0
    assert "global-skills: good.md" in out
    target = target_dir / "good.md"
    assert not target.is_symlink()
    assert target.read_text(encoding="utf-8") == "good\n"
    assert secret.read_text(encoding="utf-8") == "TARGET SECRET\n"


def test_missing_source_is_reported_and_not_published(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A manifest naming an absent source fails the check."""
    root, _, _ = _setup(monkeypatch, tmp_path)
    manifest = _write_manifest(
        root,
        [_file_asset("global-instructions", "AGENTS.md", "~/.agents/AGENTS.md")],
    )

    code, out = _run(capsys, ["--check", "--manifest", str(manifest)])

    assert code == 1
    assert "source missing" in out
    assert "RESULT: drift detected against the home assets." in out


def test_missing_manifest_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing manifest is reported on stderr with exit 2."""
    code = main(["--manifest", str(tmp_path / "nope.json")])

    assert code == 2
    assert "manifest not found" in capsys.readouterr().err


@pytest.mark.parametrize(
    "bad_asset",
    [
        _file_asset("x", "../outside.md", "~/.agents/AGENTS.md"),
        _file_asset("x", "AGENTS.md", "/tmp/not-home.md"),
        _file_asset("x", "/absolute.md", "~/.agents/AGENTS.md"),
    ],
)
def test_manifest_rejects_escaping_sources_and_non_home_targets(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    bad_asset: dict[str, object],
) -> None:
    """Manifest roots and home targets are validated before any write."""
    root = tmp_path / "assets"
    manifest = _write_manifest(root, [bad_asset])

    code = main(["--check", "--manifest", str(manifest)])

    assert code == 2
    assert "error:" in capsys.readouterr().err


def test_manifest_does_not_combine_check_with_publish(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The modes are mutually exclusive."""
    root, _, _ = _setup(monkeypatch, tmp_path)
    (root / "AGENTS.md").write_text("x\n", encoding="utf-8")
    manifest = _write_manifest(
        root,
        [_file_asset("global-instructions", "AGENTS.md", "~/.agents/AGENTS.md")],
    )

    with pytest.raises(SystemExit):
        main(["--check", "--publish", "--manifest", str(manifest)])
