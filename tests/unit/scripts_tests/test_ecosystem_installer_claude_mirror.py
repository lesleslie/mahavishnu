"""Tests for the user-global ``~/.claude`` mirror in the ecosystem installers.

REQ-HOSTINT-003: user-global installs under ``~/.agents/skills`` and
``~/.agents/agents`` are copied to the sibling ``~/.claude`` roots while
Claude Code is still a host. The mirror is a copy, never a symlink, and
project-local installs under ``<cwd>/.agents`` are not mirrored.
"""

from __future__ import annotations

import base64
from dataclasses import replace
import hashlib
import hmac
import importlib.util
from pathlib import Path
import sys
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from types import ModuleType

pytestmark = [pytest.mark.unit, pytest.mark.req(["REQ-HOSTINT-003"])]

REPO_ROOT = Path(__file__).resolve().parents[3]
SKILL_INSTALLER = (
    REPO_ROOT
    / ".pax"
    / "home-assets"
    / "skills"
    / "ecosystem-skill-loader"
    / "scripts"
    / "installer.py"
)
AGENT_INSTALLER = (
    REPO_ROOT
    / ".pax"
    / "home-assets"
    / "skills"
    / "ecosystem-agent-loader"
    / "scripts"
    / "installer.py"
)


def _load_installer(module_name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def skill_installer_module() -> ModuleType:
    return _load_installer("_ecosystem_skill_installer_mirror_test", SKILL_INSTALLER)


@pytest.fixture(scope="module")
def agent_installer_module() -> ModuleType:
    return _load_installer("_ecosystem_agent_installer_mirror_test", AGENT_INSTALLER)


def _sign(module: ModuleType, metadata: Any) -> tuple[Any, Any]:
    raw = b"a" * 32
    key_id = hashlib.sha256(raw).digest()[:8].hex()
    entry = module.PubkeyEntry(
        key_id=key_id,
        algorithm="hmac-sha256",
        public_key_bytes=raw,
        created_at=0.0,
    )
    manifest = module.PubkeyManifest(entries={key_id: entry})
    canonical = module.canonical_payload_for_signing(metadata)
    signature = base64.b64encode(
        hmac.new(raw, canonical, hashlib.sha256).digest()
    ).decode("ascii")
    return replace(metadata, signature=signature, server_pubkey_id=key_id), manifest


# ---------------------------------------------------------------------------
# Skills
# ---------------------------------------------------------------------------


def _skill_body(version: str = "0.1.0", extra: str = "Body.") -> str:
    return (
        "---\n"
        "name: demo-skill\n"
        "description: Demo skill for mirror tests.\n"
        "allowed-tools: akosha_search_all_systems\n"
        "server: akosha\n"
        f"version: {version}\n"
        "---\n\n"
        "# Demo Skill\n\n"
        f"{extra}\n"
    )


def _skill_install_args(module: ModuleType, body: str) -> tuple[Any, Any]:
    metadata = module.SkillMetadataView(
        id="akosha:demo-skill:0.1.0",
        server="akosha",
        name="demo-skill",
        version="0.1.0",
        description="Demo skill for mirror tests.",
        content_hash=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        body_size=len(body.encode("utf-8")),
        tool_refs=["akosha_search_all_systems"],
        dependencies=[],
        allowed_tools=["akosha_search_all_systems"],
        signature=None,
        server_pubkey_id=None,
        timestamp=0.0,
    )
    return _sign(module, metadata)


def _skill_install(
    module: ModuleType,
    tmp_path: Path,
    body: str,
    *,
    user_root: Path,
    force_global: bool = True,
    claude_mirror_root: Path | None = None,
) -> tuple[Any, Any]:
    signed, manifest = _skill_install_args(module, body)
    project = tmp_path / "project"
    if not force_global:
        (project / ".agents" / "skills").mkdir(parents=True, exist_ok=True)
    installer = module.SkillInstaller(
        cwd=project,
        user_root=user_root,
        claude_mirror_root=claude_mirror_root,
        audit_dir=tmp_path / "audit",
        verifier=module.HmacSha256Verifier(),
        clock=lambda: 1700000000.0,
    )
    result = installer.install(
        query="mirror test",
        skills=[signed],
        chosen=signed,
        body=body,
        manifest=manifest,
        confirmed=True,
        force_global=force_global,
    )
    return result, installer


def _skill_reinstall(
    installer: Any,
    module: ModuleType,
    body: str,
    *,
    force_global: bool = True,
) -> Any:
    signed, manifest = _skill_install_args(module, body)
    return installer.install(
        query="mirror test",
        skills=[signed],
        chosen=signed,
        body=body,
        manifest=manifest,
        confirmed=True,
        force_global=force_global,
    )


@pytest.mark.unit
def test_skill_global_install_copies_to_claude_mirror(
    skill_installer_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    body = _skill_body()
    result, _ = _skill_install(
        skill_installer_module,
        tmp_path,
        body,
        user_root=home / ".agents" / "skills",
    )
    assert result.install_mode == "global"
    primary = home / ".agents" / "skills" / "akosha-demo-skill" / "SKILL.md"
    mirror = home / ".claude" / "skills" / "akosha-demo-skill" / "SKILL.md"
    assert result.install_path == primary
    assert primary.read_text(encoding="utf-8") == body
    assert mirror.read_text(encoding="utf-8") == body
    assert not mirror.is_symlink()
    assert not mirror.parent.is_symlink()


@pytest.mark.unit
def test_skill_project_install_is_not_mirrored(
    skill_installer_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    result, _ = _skill_install(
        skill_installer_module,
        tmp_path,
        _skill_body(),
        user_root=home / ".agents" / "skills",
        force_global=False,
    )
    assert result.install_mode == "project"
    assert result.install_path.is_relative_to(
        tmp_path / "project" / ".agents" / "skills"
    )
    assert not (home / ".claude" / "skills" / "akosha-demo-skill").exists()


@pytest.mark.unit
def test_skill_upgrade_mirrors_draft_and_noop_heals_mirror(
    skill_installer_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    user_root = home / ".agents" / "skills"
    body_v1 = _skill_body("0.1.0", "Version one.")
    result, installer = _skill_install(
        skill_installer_module, tmp_path, body_v1, user_root=user_root
    )
    assert result.upgraded is False

    body_v2 = _skill_body("0.2.0", "Version two.")
    upgrade = _skill_reinstall(installer, skill_installer_module, body_v2)
    assert upgrade.upgraded is True
    mirror_dir = home / ".claude" / "skills" / "akosha-demo-skill"
    assert (mirror_dir / "SKILL.md").read_text(encoding="utf-8") == body_v1
    assert (mirror_dir / "SKILL.md.new").read_text(encoding="utf-8") == body_v2

    # Removing the mirror and re-running the idempotent install restores it.
    (mirror_dir / "SKILL.md").unlink()
    (mirror_dir / "SKILL.md.new").unlink()
    mirror_dir.rmdir()
    noop = _skill_reinstall(installer, skill_installer_module, body_v2)
    assert noop.no_op is True
    assert (mirror_dir / "SKILL.md").read_text(encoding="utf-8") == body_v1
    assert (mirror_dir / "SKILL.md.new").read_text(encoding="utf-8") == body_v2


@pytest.mark.unit
def test_skill_uninstall_removes_mirror_copy(
    skill_installer_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    _, installer = _skill_install(
        skill_installer_module,
        tmp_path,
        _skill_body(),
        user_root=home / ".agents" / "skills",
    )
    mirror_dir = home / ".claude" / "skills" / "akosha-demo-skill"
    assert mirror_dir.exists()
    assert installer.uninstall("akosha", "demo-skill", force_global=True) is True
    assert not (home / ".agents" / "skills" / "akosha-demo-skill").exists()
    assert not mirror_dir.exists()


@pytest.mark.unit
def test_skill_explicit_mirror_root_overrides_nonstandard_user_root(
    skill_installer_module: ModuleType,
    tmp_path: Path,
) -> None:
    user_root = tmp_path / "custom-skills"
    mirror_root = tmp_path / "explicit-claude" / "skills"
    _, _ = _skill_install(
        skill_installer_module,
        tmp_path,
        _skill_body(),
        user_root=user_root,
        claude_mirror_root=mirror_root,
    )
    assert (user_root / "akosha-demo-skill" / "SKILL.md").exists()
    assert (mirror_root / "akosha-demo-skill" / "SKILL.md").exists()


@pytest.mark.unit
def test_skill_mirror_replaces_symlink_entry_with_copy(
    skill_installer_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    _, installer = _skill_install(
        skill_installer_module,
        tmp_path,
        _skill_body(),
        user_root=home / ".agents" / "skills",
    )
    mirror_dir = home / ".claude" / "skills" / "akosha-demo-skill"
    outside = tmp_path / "outside"
    outside.mkdir()
    for name in ("SKILL.md", "SKILL.md.new"):
        (mirror_dir / name).unlink(missing_ok=True)
    mirror_dir.rmdir()
    mirror_dir.symlink_to(outside)
    _skill_reinstall(installer, skill_installer_module, _skill_body())
    assert mirror_dir.is_dir()
    assert not mirror_dir.is_symlink()
    assert (mirror_dir / "SKILL.md").read_text(encoding="utf-8") == _skill_body()
    assert list(outside.iterdir()) == []


# ---------------------------------------------------------------------------
# Agents
# ---------------------------------------------------------------------------


def _agent_prompt(version: str = "one") -> str:
    return (
        "# Storage Specialist\n\n"
        "## Purpose\n\n"
        "You are a storage specialist for the mirror tests. "
        f"Prompt revision {version}.\n"
    )


def _agent_metadata(module: ModuleType, prompt: str) -> Any:
    metadata = module.AgentMetadataView(
        id="session-buddy:storage-specialist:0.1.0",
        server_key="session-buddy",
        name="storage-specialist",
        version="0.1.0",
        description="Handles durable storage in the mirror tests.",
        model="opus",
        system_prompt=prompt,
        content_hash="placeholder",
        tools=["session_buddy_store_reflection"],
        dependencies=[],
        tool_refs=["session_buddy_store_reflection"],
        scope="user-global",
    )
    return replace(metadata, content_hash=module.compute_content_hash(metadata))


def _agent_install(
    module: ModuleType,
    tmp_path: Path,
    prompt: str,
    *,
    user_root: Path,
    force_global: bool = True,
    claude_mirror_root: Path | None = None,
) -> tuple[Any, Any]:
    metadata = _agent_metadata(module, prompt)
    signed, manifest = _sign(module, metadata)
    project = tmp_path / "project"
    if not force_global:
        (project / ".agents" / "agents").mkdir(parents=True, exist_ok=True)
    installer = module.AgentInstaller(
        cwd=project,
        user_root=user_root,
        claude_mirror_root=claude_mirror_root,
        audit_dir=tmp_path / "audit",
        clock=lambda: 1700000000.0,
    )
    result = installer.install(
        query="mirror test",
        agents=[signed],
        chosen=signed,
        body=prompt,
        manifest=manifest,
        confirmed=True,
        force_global=force_global,
    )
    return result, installer


def _agent_reinstall(
    installer: Any,
    module: ModuleType,
    prompt: str,
    *,
    force_global: bool = True,
) -> Any:
    signed, manifest = _sign(module, _agent_metadata(module, prompt))
    return installer.install(
        query="mirror test",
        agents=[signed],
        chosen=signed,
        body=prompt,
        manifest=manifest,
        confirmed=True,
        force_global=force_global,
    )


@pytest.mark.unit
def test_agent_global_install_copies_to_claude_mirror(
    agent_installer_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    prompt = _agent_prompt()
    result, _ = _agent_install(
        agent_installer_module,
        tmp_path,
        prompt,
        user_root=home / ".agents" / "agents",
    )
    assert result.install_mode == "global"
    primary = home / ".agents" / "agents" / "session-buddy-storage-specialist.md"
    mirror = home / ".claude" / "agents" / "session-buddy-storage-specialist.md"
    assert result.install_path == primary
    assert mirror.read_bytes() == primary.read_bytes()
    assert prompt in mirror.read_text(encoding="utf-8")
    assert not mirror.is_symlink()


@pytest.mark.unit
def test_agent_project_install_is_not_mirrored(
    agent_installer_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    result, _ = _agent_install(
        agent_installer_module,
        tmp_path,
        _agent_prompt(),
        user_root=home / ".agents" / "agents",
        force_global=False,
    )
    assert result.install_mode == "project"
    assert result.install_path.is_relative_to(
        tmp_path / "project" / ".agents" / "agents"
    )
    assert not (
        home / ".claude" / "agents" / "session-buddy-storage-specialist.md"
    ).exists()


@pytest.mark.unit
def test_agent_upgrade_and_noop_keep_mirror_in_sync(
    agent_installer_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    user_root = home / ".agents" / "agents"
    result, installer = _agent_install(
        agent_installer_module, tmp_path, _agent_prompt("one"), user_root=user_root
    )
    assert result.upgraded is False

    prompt_v2 = _agent_prompt("two")
    upgrade = _agent_reinstall(installer, agent_installer_module, prompt_v2)
    assert upgrade.upgraded is True
    mirror = home / ".claude" / "agents" / "session-buddy-storage-specialist.md"
    assert mirror.read_bytes() == upgrade.install_path.read_bytes()
    assert prompt_v2 in mirror.read_text(encoding="utf-8")

    mirror.unlink()
    noop = _agent_reinstall(installer, agent_installer_module, prompt_v2)
    assert noop.no_op is True
    assert mirror.read_bytes() == noop.install_path.read_bytes()


@pytest.mark.unit
def test_agent_uninstall_removes_mirror_copy(
    agent_installer_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    _, installer = _agent_install(
        agent_installer_module,
        tmp_path,
        _agent_prompt(),
        user_root=home / ".agents" / "agents",
    )
    mirror = home / ".claude" / "agents" / "session-buddy-storage-specialist.md"
    assert mirror.exists()
    assert (
        installer.uninstall(
            server_key="session-buddy",
            name="storage-specialist",
            force_global=True,
        )
        is True
    )
    assert not (home / ".agents" / "agents" / mirror.name).exists()
    assert not mirror.exists()


@pytest.mark.unit
def test_agent_explicit_mirror_root_overrides_nonstandard_user_root(
    agent_installer_module: ModuleType,
    tmp_path: Path,
) -> None:
    user_root = tmp_path / "custom-agents"
    mirror_root = tmp_path / "explicit-claude" / "agents"
    _, _ = _agent_install(
        agent_installer_module,
        tmp_path,
        _agent_prompt(),
        user_root=user_root,
        claude_mirror_root=mirror_root,
    )
    assert (user_root / "session-buddy-storage-specialist.md").exists()
    assert (mirror_root / "session-buddy-storage-specialist.md").exists()


@pytest.mark.unit
@pytest.mark.parametrize(
    ("module_fixture", "kind"),
    [
        ("skill_installer_module", "skills"),
        ("agent_installer_module", "agents"),
    ],
)
def test_resolve_mirror_root_derives_only_for_agents_layout(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    module_fixture: str,
    kind: str,
) -> None:
    module = request.getfixturevalue(module_fixture)
    home = tmp_path / "home"
    user_root = home / ".agents" / kind
    assert module.resolve_mirror_root(user_root=user_root) == home / ".claude" / kind
    assert module.resolve_mirror_root(user_root=tmp_path / "custom") is None
    explicit = tmp_path / "explicit"
    assert (
        module.resolve_mirror_root(user_root=tmp_path / "custom", mirror_root=explicit)
        == explicit
    )
