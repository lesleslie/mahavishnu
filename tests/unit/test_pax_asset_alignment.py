"""Guard the tracked Pax assets against Claude-only harness constructs.

Mahavishnu supports Pydantic AI and Pax (``docs/decisions/2026-12-19-pax-pydantic-ai-only.md``).
The repo-scoped ``.agents/`` assets and the home-scoped ``.pax/home-assets/`` assets are
loaded and published by Pax, so they must use Pax tool names (``read_file``, ``delegate_task``,
``<server>_<tool>`` for MCP tools) instead of Claude Code's names and CLI.
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

SCAN_ROOTS = (
    REPO_ROOT / ".agents",
    REPO_ROOT / ".pax" / "home-assets",
    REPO_ROOT / ".pax" / "hooks",
)

SCAN_SUFFIXES = {".md", ".py", ".sh", ".json", ".yaml", ".yml", ".txt"}

#: Paths that legitimately describe other harnesses or keep their wire shape:
#: third-party docs, migration/legacy references, the Claude/Anthropic specialist agents,
#: hook scripts that translate Pax payloads into Claude's shape, and their fixtures.
ALLOWED_PATH_PARTS = (
    "pax/plugins/harness_hooks.py",
    "pax/hooks/",
    "/tests/",
    "writing-skills/references/anthropic-best-practices.md",
    "using-superpowers/references/",
    "migrating-claude-agent-sdk-to-pydantic-ai/",
    "building-pydantic-ai-agents/",
    "pydantic-ai-harness/",
    "logfire-",
    "agents/anthropic-claude-specialist.md",
    "agents/claude-environment-auditor.md",
    "skills/atlas/",
    "skills/atlas-setup/",
    "skills/session-archaeologist/",
    "skills/bodai-worktree-cleanup/",
    "skills/duckdb-read-memories/",
    "skills/runpod-migrate/scripts/rp_api_inventory.py",
    "skills/mahavishnu/",
    "agents/mahavishnu-specialist.md",
)

FORBIDDEN_PATTERNS: dict[str, re.Pattern[str]] = {
    "Claude MCP tool name": re.compile(r"mcp__"),
    "Claude CLI invocation": re.compile(
        r"\bclaude\s+(?:mcp\s+add|-p\b|--print|--plugin-dir)\b"
    ),
    "Claude harness path/name": re.compile(
        r"Claude Code|Claude\.ai|Claude Desktop|CLAUDE\.md|CLAUDE_PLUGIN_ROOT"
        r"|~/.claude|\.claude/"
    ),
    "Claude tool name": re.compile(
        r"`(?:Read|Write|Edit|MultiEdit|Grep|Glob|LS|Bash|Skill|TodoWrite"
        r"|AskUserQuestion|Task)`"
    ),
}

LOADER_SKILLS = (
    REPO_ROOT / ".pax" / "home-assets" / "skills" / "ecosystem-agent-loader",
    REPO_ROOT / ".pax" / "home-assets" / "skills" / "ecosystem-skill-loader",
)


def _is_allowed(path: Path) -> bool:
    posix = path.as_posix()
    return any(part in posix for part in ALLOWED_PATH_PARTS)


def _scanned_files() -> list[Path]:
    files: list[Path] = []
    for root in SCAN_ROOTS:
        if not root.exists():
            continue
        for path in sorted(root.rglob("*")):
            posix = path.as_posix()
            if not path.is_file() or path.suffix not in SCAN_SUFFIXES:
                continue
            if any(
                skipped in posix
                for skipped in ("/__pycache__/", "/.archive/", "/node_modules/")
            ):
                continue
            if _is_allowed(path):
                continue
            files.append(path)
    return files


def _skill_names(root: Path) -> set[str]:
    if not root.exists():
        return set()
    return {path.parent.name for path in root.glob("*/SKILL.md")}


@pytest.mark.unit
def test_repo_and_home_skill_names_do_not_collide() -> None:
    """Pax warns and skips repo skills shadowed by an identically named home skill.

    A skill is owned by exactly one scope: project-scoped skills live under
    ``.agents/skills/`` and machine-wide skills live under
    ``.pax/home-assets/skills/`` (published to ``~/.agents/skills/``).
    """
    repo_skills = _skill_names(REPO_ROOT / ".agents" / "skills")
    home_skills = _skill_names(REPO_ROOT / ".pax" / "home-assets" / "skills")
    duplicates = sorted(repo_skills & home_skills)
    assert duplicates == [], (
        "skill names must not be tracked in both repo and home scopes "
        f"(Pax skips the repo copy): {duplicates}"
    )


@pytest.mark.unit
def test_pax_assets_do_not_use_claude_harness_constructs() -> None:
    """Pax-facing assets must use Pax/Pydantic AI names, not Claude's."""
    offenders: list[str] = []
    for path in _scanned_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        for line_number, line in enumerate(text.splitlines(), start=1):
            for label, pattern in FORBIDDEN_PATTERNS.items():
                if pattern.search(line):
                    offenders.append(
                        f"{path.relative_to(REPO_ROOT)}:{line_number}: {label}: "
                        f"{line.strip()[:120]}"
                    )
    assert offenders == [], (
        "Pax assets still carry Claude-only constructs:\n" + "\n".join(offenders)
    )


@pytest.mark.unit
@pytest.mark.parametrize("skill_dir", LOADER_SKILLS, ids=lambda p: p.name)
def test_ecosystem_loader_skills_keep_their_allowed_tools_contract(
    skill_dir: Path,
) -> None:
    """The loader skills' frontmatter contract stays intact.

    Both loader skills must declare an ``allowed-tools:`` line and must not name the audit
    log path on it.
    """
    text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\n")
    assert "\n---" in text
    allowed_tools_lines = [
        line for line in text.splitlines() if line.startswith("allowed-tools:")
    ]
    assert len(allowed_tools_lines) == 1, f"{skill_dir.name} must declare allowed-tools"
    assert "audit" not in allowed_tools_lines[0].lower()
