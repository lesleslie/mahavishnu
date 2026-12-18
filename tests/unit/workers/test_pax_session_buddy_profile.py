"""The fleet worker's Session-Buddy mount is the operator's own instance.

There is one Session-Buddy on the machine, and the operator decided on
2026-12-18 that the fleet worker shares it: full two-way memory sharing, so the
worker reaches the operator's reflections and the operator's tool surface. The
check left is recognition -- a Session-Buddy mount must be that instance, not
an endpoint nobody vetted -- and it fails closed when it cannot tell.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from mahavishnu.core.errors import ValidationError
from mahavishnu.workers.pax_launch import (
    OPERATOR_SESSION_BUDDY_URL,
    SHARED_SESSION_BUDDY_PORT,
    require_operator_session_buddy_mount,
    require_pax_database,
)

if TYPE_CHECKING:
    from pathlib import Path


def _mcp_json(path: Path, servers: dict[str, object]) -> Path:
    config = path / "mcp.json"
    config.write_text(json.dumps({"servers": servers}), encoding="utf-8")
    return config


def _launchable_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A profile that passes every launch check except the one under test."""
    root = tmp_path / "profile"
    (root / "plugins").mkdir(parents=True)
    (root / "plugins" / "mahavishnu_worker_policy.py").write_text("", encoding="utf-8")
    (root / "config.db").touch()
    monkeypatch.setenv("MAHAVISHNU_PAX_HOME", str(root))
    monkeypatch.setenv("MAHAVISHNU_PAX_DATABASE", str(root / "config.db"))
    return root


class TestMountCheck:
    def test_the_operator_endpoint_is_on_the_shared_port(self) -> None:
        assert f":{SHARED_SESSION_BUDDY_PORT}/" in OPERATOR_SESSION_BUDDY_URL

    def test_no_mcp_json_or_no_session_buddy_mount_passes(self, tmp_path: Path) -> None:
        require_operator_session_buddy_mount(tmp_path / "mcp.json")
        config = _mcp_json(tmp_path, {"other": {"type": "http", "url": "http://h/mcp"}})
        require_operator_session_buddy_mount(config)

    @pytest.mark.parametrize(
        ("name", "url"),
        [
            ("session-buddy", OPERATOR_SESSION_BUDDY_URL),
            ("session_buddy", "http://127.0.0.1:8678/mcp"),
            ("session-buddy", "http://localhost:8678/mcp/"),
            ("memory", "http://[::1]:8678/mcp"),
        ],
    )
    def test_the_operators_instance_is_accepted_however_it_is_spelled(
        self, tmp_path: Path, name: str, url: str
    ) -> None:
        config = _mcp_json(tmp_path, {name: {"type": "http", "url": url}})
        require_operator_session_buddy_mount(config)

    @pytest.mark.parametrize(
        ("name", "server"),
        [
            # A third endpoint nobody vetted, by name.
            ("session-buddy", {"type": "http", "url": "http://localhost:8679/mcp"}),
            ("session_buddy", {"type": "http", "url": "http://localhost:9999/mcp"}),
            ("Session-Buddy", {"type": "http", "url": "http://otherhost:8678/mcp"}),
            # The shared port, but not the operator's endpoint.
            ("memory", {"type": "http", "url": "http://127.0.0.1:8678/other"}),
        ],
    )
    def test_an_unrecognised_session_buddy_endpoint_is_refused(
        self, tmp_path: Path, name: str, server: dict[str, str]
    ) -> None:
        config = _mcp_json(tmp_path, {name: server})
        with pytest.raises(ValidationError, match="operator's Session-Buddy"):
            require_operator_session_buddy_mount(config)

    @pytest.mark.parametrize(
        "server",
        [
            {"type": "stdio", "command": "session-buddy"},
            {"type": "http", "url": ""},
            "http://localhost:8678/mcp",
        ],
    )
    def test_a_session_buddy_mount_without_a_url_is_refused(
        self, tmp_path: Path, server: object
    ) -> None:
        config = _mcp_json(tmp_path, {"session-buddy": server})
        with pytest.raises(ValidationError, match="operator's Session-Buddy"):
            require_operator_session_buddy_mount(config)

    @pytest.mark.parametrize("body", ["not json", "[]", '{"servers": []}'])
    def test_an_unreadable_config_fails_closed(self, tmp_path: Path, body: str) -> None:
        config = tmp_path / "mcp.json"
        config.write_text(body, encoding="utf-8")
        with pytest.raises(ValidationError, match="cannot read"):
            require_operator_session_buddy_mount(config)


class TestLaunchPathsEnforceIt:
    """Both launch paths call ``require_pax_database``, so the check lives there."""

    def test_launch_proceeds_with_the_operators_instance(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _launchable_profile(tmp_path, monkeypatch)
        _mcp_json(
            root,
            {"session-buddy": {"type": "http", "url": OPERATOR_SESSION_BUDDY_URL}},
        )
        assert require_pax_database() == str((root / "config.db").resolve())

    def test_launch_is_refused_while_the_profile_mounts_another_instance(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _launchable_profile(tmp_path, monkeypatch)
        _mcp_json(
            root,
            {"session-buddy": {"type": "http", "url": "http://localhost:8679/mcp"}},
        )
        with pytest.raises(ValidationError, match="operator's Session-Buddy"):
            require_pax_database()
