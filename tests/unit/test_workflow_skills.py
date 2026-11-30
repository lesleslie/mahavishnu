"""Guard the workflow playbooks' skill names and descriptions.

The workflow playbooks moved from ``.claude/commands/workflows/`` to
``.claude/skills/``. A move that renames an invocation breaks every
reference to it across the fleet, so each playbook's ``name:`` frontmatter
key is pinned here against the exact pre-move list.

Three things are pinned, because each one silently loses the playbooks:

* ``name:`` — the invocation name. Without it the skill loader falls back
  to the directory name (``automation-orchestration``), which would rename
  every workflow.
* ``description:`` — the discovery text Claude matches a request against.
  A skill with no description is dropped by the loader, and the playbook
  becomes undiscoverable. That is the same failure mode the playbooks had
  under ``.claude/commands/``, so it is pinned rather than assumed.
* the directory depth — Claude Code's project skill loader scans
  ``.claude/skills/*/SKILL.md`` one level deep. A playbook nested any
  deeper (``.claude/skills/workflows/<category>/<slug>/SKILL.md``) is not
  discovered at all: the skill exists on disk and is invisible to the
  catalogue. Verified against Claude Code 2.1.332 — a skill two levels
  under ``.claude/skills/`` does not appear in the listing, while one level
  does.

The catalog's routing table is pinned too. The catalog used to name 8 of
its 17 siblings and gesture at the four deployment workflows with a phrase
("the deployment workflow in the same category") that resolved to nothing:
the catalog's own ``category:`` is ``workflow`` and those four carry
``category: deployment``. A sibling the catalog cannot name is a sibling no
reader can reach.
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS_DIR = REPO_ROOT / ".claude" / "skills"
OLD_WORKFLOWS_DIR = REPO_ROOT / ".claude" / "commands" / "workflows"
CATALOG_DIR = "WORKFLOW-CATALOG"

# The invocation names the playbooks carried before the move. A skill's
# name comes from its directory unless frontmatter pins it, so this list is
# the contract the move must not break.
WORKFLOW_SKILL_NAMES = {
    "workflows:WORKFLOW-CATALOG",
    "workflows:automation:automation-orchestration",
    "workflows:deployment:api-versioning",
    "workflows:deployment:container-deployment",
    "workflows:deployment:database-migration",
    "workflows:deployment:ml-pipeline",
    "workflows:deployment:release-governance",
    "workflows:feature:feature-delivery-lifecycle",
    "workflows:feature:product-discovery-sprint",
    "workflows:maintenance:disaster-recovery",
    "workflows:maintenance:improve-agent",
    "workflows:maintenance:incident-response",
    "workflows:maintenance:legacy-modernize",
    "workflows:maintenance:security-hardening",
    "workflows:maintenance:stability-lifecycle",
    "workflows:monitoring:adoption-analytics",
    "workflows:monitoring:task-orchestration-review",
    "workflows:multi-stage-code-review",
    "workflows:plan-then-execute",
}

pytestmark = pytest.mark.unit


def _frontmatter(path: Path) -> dict[str, Any]:
    """Parse the YAML frontmatter block of ``path``.

    Line-anchored, mirroring ``scripts/regenerate_plan_index.py``:
    the block opens on a first line of ``---`` and closes on the next
    line that is exactly ``---``. A body that happens to contain ``---
    lines is not mistaken for the closer.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines, f"{path} is empty"
    assert lines[0].rstrip() == "---", f"{path} has no frontmatter block"
    for index in range(1, len(lines)):
        if lines[index].rstrip() == "---":
            parsed = yaml.safe_load("\n".join(lines[1:index]))
            assert isinstance(parsed, dict), f"{path} frontmatter is not a mapping"
            return parsed
    raise AssertionError(f"{path} has an unterminated frontmatter block")


def _workflow_skill_files() -> list[Path]:
    """Every skill document whose frontmatter names a workflow playbook."""
    if not SKILLS_DIR.is_dir():
        return []
    found = []
    for path in sorted(SKILLS_DIR.rglob("SKILL.md")):
        try:
            name = str(_frontmatter(path).get("name", ""))
        except AssertionError:
            continue
        if name.startswith("workflows:"):
            found.append(path)
    return found


def test_workflow_skills_are_present() -> None:
    """All nineteen playbooks live under ``.claude/skills`` now."""
    files = _workflow_skill_files()
    assert len(files) == len(WORKFLOW_SKILL_NAMES), (
        f"expected {len(WORKFLOW_SKILL_NAMES)} workflow skills, "
        f"found {len(files)}: {[str(f) for f in files]}"
    )


def test_every_workflow_skill_has_name_and_description() -> None:
    """Every playbook carries both frontmatter keys the loader needs."""
    files = _workflow_skill_files()
    assert len(files) == len(WORKFLOW_SKILL_NAMES), (
        f"expected {len(WORKFLOW_SKILL_NAMES)} workflow skills, found {len(files)}"
    )
    missing: list[str] = []
    for path in files:
        frontmatter = _frontmatter(path)
        name = frontmatter.get("name")
        description = frontmatter.get("description")
        if not name or not str(name).strip():
            missing.append(f"{path}: no name")
        if not description or not str(description).strip():
            missing.append(f"{path}: no description")
    assert not missing, "workflow skills missing frontmatter: " + "; ".join(missing)


def test_workflow_skill_names_are_unchanged() -> None:
    """The set of skill names equals the pre-move invocation names exactly.

    This is the guard against a move that renames an invocation: an
    extra name, a missing name, or a renamed one all fail here.
    """
    found = {
        str(_frontmatter(path).get("name", "")) for path in _workflow_skill_files()
    }
    assert found == WORKFLOW_SKILL_NAMES, (
        "workflow skill names drifted from the pre-move list. "
        f"missing={sorted(WORKFLOW_SKILL_NAMES - found)} "
        f"unexpected={sorted(found - WORKFLOW_SKILL_NAMES)}"
    )


def test_workflow_skills_sit_one_level_under_the_skills_dir() -> None:
    """Every playbook is discoverable by Claude Code's skill loader.

    The loader scans ``.claude/skills/*/SKILL.md`` — one level. A playbook
    one directory deeper exists on disk and never reaches the catalogue,
    so the depth is pinned here rather than left to a future reshuffle.
    """
    nested = [
        str(path.relative_to(REPO_ROOT))
        for path in _workflow_skill_files()
        if path.parent.parent != SKILLS_DIR
    ]
    assert not nested, (
        "workflow skills nested deeper than .claude/skills/<name>/SKILL.md "
        f"are not discovered by the skill loader: {nested}"
    )


def test_every_workflow_skill_has_a_body() -> None:
    """Every playbook carries the procedure, not just its frontmatter.

    A skill reduced to frontmatter alone passes the name and description
    checks: Claude Code loads it, matches the description, and hands the
    model an empty procedure. The body is the playbook.
    """
    empty: list[str] = []
    for path in _workflow_skill_files():
        lines = path.read_text(encoding="utf-8").splitlines()
        try:
            close = next(
                index
                for index in range(1, len(lines))
                if lines[index].rstrip() == "---"
            )
        except StopIteration:  # pragma: no cover - _frontmatter already asserts
            empty.append(f"{path}: unterminated frontmatter")
            continue
        body = "\n".join(lines[close + 1 :]).strip()
        if len(body) < 200:
            empty.append(f"{path}: body is {len(body)} characters")
    assert not empty, "workflow skills with no usable body: " + "; ".join(empty)


def test_no_workflow_playbooks_remain_under_commands() -> None:
    """``.claude/commands/workflows`` is gone — the playbooks moved."""
    assert not OLD_WORKFLOWS_DIR.exists(), (
        f"stale workflow commands remain at {OLD_WORKFLOWS_DIR}"
    )


def _catalog_risk_rows() -> dict[str, str]:
    """Map each workflow slug to the risk the catalog prints for it.

    The catalog's risk table carries the sibling's path in the third
    column and the risk in the first, so a row is found by its path cell
    and the risk is read from the same row — never from a separate
    table that could drift.
    """
    catalog = SKILLS_DIR / CATALOG_DIR / "SKILL.md"
    rows: dict[str, str] = {}
    for line in catalog.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip().strip("`") for cell in stripped.strip("|").split("|")]
        if len(cells) < 5:
            continue
        match = re.fullmatch(r"\.\./([A-Za-z0-9._-]+)/SKILL\.md", cells[2])
        if match:
            rows[match.group(1)] = cells[0]
    return rows


def test_the_catalog_routes_to_every_workflow_skill() -> None:
    """Every sibling workflow is reachable from the catalog.

    The catalog named 8 of its 17 siblings and covered four more with a
    phrase that resolved to nothing ("the deployment workflow in the same
    category" — the catalog's own ``category:`` is ``workflow``, and those
    four carry ``category: deployment``). A sibling the catalog does not
    name is a sibling no reader can reach.
    """
    rows = _catalog_risk_rows()
    missing = sorted(
        path.parent.name
        for path in _workflow_skill_files()
        if path.parent.name != CATALOG_DIR and path.parent.name not in rows
    )
    assert not missing, f"workflow skills the catalog does not route to: {missing}"


def test_the_catalog_prints_each_workflow_s_own_risk() -> None:
    """The catalog's risk column is the workflow's own frontmatter value.

    The catalog tells the reader to "choose the workflow that matches the
    largest risk". That instruction is only actionable if the risk it
    prints is the risk the workflow declares, so the two are compared
    here rather than assumed.
    """
    rows = _catalog_risk_rows()
    mismatched: list[str] = []
    for path in _workflow_skill_files():
        slug = path.parent.name
        if slug not in rows:
            continue
        declared = str(_frontmatter(path).get("risk", ""))
        if rows[slug] != declared:
            mismatched.append(
                f"{slug}: catalog says {rows[slug]!r}, frontmatter says {declared!r}"
            )
    assert not mismatched, "catalog risk values drifted: " + "; ".join(mismatched)
