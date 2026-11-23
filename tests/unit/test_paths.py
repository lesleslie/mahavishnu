"""Unit tests for core.paths."""

from __future__ import annotations

from pathlib import Path

from mahavishnu.core import paths


def test_path_helper_functions_join_components() -> None:
    assert paths.get_data_path("a", "b.txt") == paths.DATA_DIR / "a" / "b.txt"
    assert paths.get_config_path("cfg.yaml") == paths.CONFIG_DIR / "cfg.yaml"
    assert paths.get_cache_path("x", "y") == paths.CACHE_DIR / "x" / "y"
    assert paths.get_state_path("s.db") == paths.STATE_DIR / "s.db"
    assert paths.get_log_path("app.log") == paths.LOG_DIR / "app.log"
    assert paths.get_audit_path("audit.log") == paths.AUDIT_DIR / "audit.log"


def test_interpolate_launchd_paths_replaces_install_tokens(tmp_path: Path) -> None:
    template = (
        "%REPO_ROOT%/bin/tool --home %USER_HOME% "
        "%USER_HOME%/.local/state/tool.log"
    )

    rendered = paths.interpolate_launchd_paths(
        template,
        repo_root=tmp_path / "checkout",
        user_home=tmp_path / "home",
    )

    assert rendered == (
        f"{tmp_path}/checkout/bin/tool --home {tmp_path}/home "
        f"{tmp_path}/home/.local/state/tool.log"
    )
    assert "%REPO_ROOT%" not in rendered
    assert "%USER_HOME%" not in rendered


def test_interpolate_launchd_paths_escapes_xml_values() -> None:
    """Machine paths become valid XML text before launchd sees them."""
    rendered = paths.interpolate_launchd_paths(
        "%REPO_ROOT%/%USER_HOME%",
        repo_root=Path("/tmp/repo&checkout"),
        user_home=Path("/tmp/home<user>"),
    )

    assert rendered == "/tmp/repo&amp;checkout//tmp/home&lt;user&gt;"


def test_ensure_directories_creates_all_expected_directories(
    tmp_path: Path, monkeypatch
) -> None:
    data = tmp_path / "data"
    config = tmp_path / "config"
    cache = tmp_path / "cache"
    state = tmp_path / "state"
    log = state / "logs"
    audit = state / "audit"

    monkeypatch.setattr(paths, "DATA_DIR", data)
    monkeypatch.setattr(paths, "CONFIG_DIR", config)
    monkeypatch.setattr(paths, "CACHE_DIR", cache)
    monkeypatch.setattr(paths, "STATE_DIR", state)
    monkeypatch.setattr(paths, "LOG_DIR", log)
    monkeypatch.setattr(paths, "AUDIT_DIR", audit)

    paths.ensure_directories()

    assert data.is_dir()
    assert config.is_dir()
    assert cache.is_dir()
    assert state.is_dir()
    assert log.is_dir()
    assert audit.is_dir()


def test_migrate_legacy_data_returns_false_when_legacy_missing(tmp_path: Path) -> None:
    missing = tmp_path / "missing.db"
    new = tmp_path / "new.db"
    assert paths.migrate_legacy_data(missing, new) is False
    assert not new.exists()


def test_migrate_legacy_data_returns_false_when_destination_exists(
    tmp_path: Path,
) -> None:
    legacy = tmp_path / "legacy.db"
    legacy.write_text("legacy")
    new = tmp_path / "new.db"
    new.write_text("existing")

    assert paths.migrate_legacy_data(legacy, new) is False
    assert new.read_text() == "existing"


def test_migrate_legacy_data_copies_file(tmp_path: Path) -> None:
    legacy = tmp_path / "legacy.db"
    legacy.write_text("content")
    new = tmp_path / "nested" / "new.db"

    assert paths.migrate_legacy_data(legacy, new) is True
    assert new.exists()
    assert new.read_text() == "content"


def test_migrate_legacy_data_copies_directory(tmp_path: Path) -> None:
    legacy_dir = tmp_path / "legacy_dir"
    legacy_dir.mkdir()
    (legacy_dir / "one.txt").write_text("one")
    nested = legacy_dir / "sub"
    nested.mkdir()
    (nested / "two.txt").write_text("two")

    new_dir = tmp_path / "new" / "copied_dir"
    assert paths.migrate_legacy_data(legacy_dir, new_dir) is True
    assert (new_dir / "one.txt").read_text() == "one"
    assert (new_dir / "sub" / "two.txt").read_text() == "two"


def test_get_worktree_base_path_uses_canonical_env_var(
    tmp_path: Path, monkeypatch: object
) -> None:
    """MAHAVISHNU_WORKTREE_BASE_PATH takes precedence."""
    target = tmp_path / "canonical"
    monkeypatch.setenv("MAHAVISHNU_WORKTREE_BASE_PATH", str(target))
    # Legacy env var must be ignored when canonical is set
    monkeypatch.setenv("MAHAVISHNU_AUTO_WORKTREE_ROOT", str(tmp_path / "legacy"))
    assert paths.get_worktree_base_path() == target.resolve()


def test_get_worktree_base_path_falls_back_to_legacy_env_var(
    tmp_path: Path, monkeypatch: object
) -> None:
    """MAHAVISHNU_AUTO_WORKTREE_ROOT is the 1-release legacy alias."""
    legacy = tmp_path / "legacy"
    monkeypatch.delenv("MAHAVISHNU_WORKTREE_BASE_PATH", raising=False)
    monkeypatch.setenv("MAHAVISHNU_AUTO_WORKTREE_ROOT", str(legacy))
    assert paths.get_worktree_base_path() == legacy.resolve()


def test_get_worktree_base_path_defaults_to_state_dir_worktrees(
    tmp_path: Path, monkeypatch: object
) -> None:
    """When neither env var is set, default to STATE_DIR / 'worktrees'.

    The default moved from ``Path.home() / "worktrees"`` to the XDG state
    directory in 97776db4 ("apply worktree convention (XDG path default)").
    ``STATE_DIR`` is looked up as a module global at call time, so patching
    it here controls the resolution.
    """
    monkeypatch.delenv("MAHAVISHNU_WORKTREE_BASE_PATH", raising=False)
    monkeypatch.delenv("MAHAVISHNU_AUTO_WORKTREE_ROOT", raising=False)
    monkeypatch.setattr(paths, "STATE_DIR", tmp_path)
    assert paths.get_worktree_base_path() == (tmp_path / "worktrees").resolve()


def test_get_worktree_base_path_expanduser_on_tilde(
    tmp_path: Path, monkeypatch: object
) -> None:
    """A leading ~ in the env var value is expanded to the user's home."""
    home = tmp_path / "home"
    (home / "worktrees").mkdir(parents=True)
    # ``Path.expanduser`` consults ``$HOME`` (and then ``Path.home()``),
    # so we set HOME to redirect both. The previous test only patched
    # ``paths.Path.home`` — that doesn't affect ``Path.expanduser``,
    # which calls the global ``pathlib.Path.home``.
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("MAHAVISHNU_WORKTREE_BASE_PATH", raising=False)
    monkeypatch.setenv("MAHAVISHNU_AUTO_WORKTREE_ROOT", "~/wt")
    assert paths.get_worktree_base_path() == (home / "wt").resolve()


def test_get_worktree_path_joins_parts(tmp_path: Path, monkeypatch: object) -> None:
    """get_worktree_path is shorthand for get_worktree_base_path() / *parts."""
    monkeypatch.setattr(paths, "STATE_DIR", tmp_path)
    monkeypatch.delenv("MAHAVISHNU_WORKTREE_BASE_PATH", raising=False)
    monkeypatch.delenv("MAHAVISHNU_AUTO_WORKTREE_ROOT", raising=False)
    assert (
        paths.get_worktree_path("mahavishnu", "feature-auth")
        == (tmp_path / "worktrees" / "mahavishnu" / "feature-auth").resolve()
    )
