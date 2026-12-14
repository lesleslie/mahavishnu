"""Guard the workflow playbooks' skill names, descriptions, and layout.

The workflow playbooks live at ``.claude/skills/<slug>/SKILL.md``, one level
under the skills directory. A skill's invocation name is its ``name:``
frontmatter key, and the skills loader the fleet's second harness uses
(Pax's ``pydantic_ai_harness``) loads a skill only when its ``name:`` is a
valid skill name *and* equals its parent directory. A namespaced name
(``workflows:<category>:<slug>``) is rejected outright, so a
playbook's name is its directory's name and the namespace lives in the
``category:`` field both harnesses ignore.

Four things are pinned, because each one silently loses the playbooks:

* ``name:`` — the invocation name, which must equal the playbook's
  directory name exactly. A name that differs is rejected by the loader
  ("must match its parent directory"), and a name that changes renames the
  invocation, which breaks every reference to it across the fleet.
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
* a loadable directory name — the loader accepts at most 64 lowercase
  letters or numbers joined by single hyphens, so a directory that is not
  in that alphabet (``WORKFLOW-CATALOG``) is skipped by Pax whatever its
  ``name:`` says. The directory names are checked here rather than
  discovered at run time, when nothing would say why the skill vanished.

The set of playbooks is pinned too. The names carry no namespace now, so
the playbooks are identified by the ``risk:`` key they all carry, and the
directories they live in are matched against a pinned list: an added,
removed, or renamed playbook fails until the pin is updated.

``risk:`` is a property of the current estate, not a promise the repo
makes to its future: it is on exactly these nineteen skills and on no
other skill the loader reads, and it is what tells a playbook from a
general skill here. A plugin skill — the symlinked ones included — that
shipped a ``risk:`` key would fail the pinned-set test loudly, with a
message about workflow skill directories — the right kind of failure, but
a message about the wrong thing. The repo's own convention is that a
skill's ``name:`` equals its directory; that convention, not ``risk:``, is
what every skill owes.

Both loader rules are therefore asserted over *every* skill the loader's
libraries hold — the real directories and the symlinked plugin skills
alike — not only over the playbooks: a general skill whose ``name:``
drifts from its directory is skipped by the loader just as silently as a
playbook's would be.

The catalog's routing table is pinned as well. The catalog used to name 8 of
its 17 siblings and gesture at the four deployment workflows with a phrase
("the deployment workflow in the same category") that resolved to nothing:
the catalog's own ``category:`` is ``workflow`` and those four carry
``category: deployment``. A sibling the catalog cannot name is a sibling no
reader can reach.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS_DIR = REPO_ROOT / ".claude" / "skills"
AGENTS_SKILLS_DIR = REPO_ROOT / ".agents" / "skills"
SKILL_LIBRARY_DIRS = (SKILLS_DIR, AGENTS_SKILLS_DIR)
OLD_WORKFLOWS_DIR = REPO_ROOT / ".claude" / "commands" / "workflows"
CATALOG_DIR = "workflow-catalog"

# The playbook directories, which are also their invocation names. A skill's
# name comes from its directory, so this list is the contract the estate
# must not drift from: an added, removed, or renamed playbook fails the
# pinned-set test until this list is updated.
WORKFLOW_SKILL_DIRECTORIES = {
    "adoption-analytics",
    "api-versioning",
    "automation-orchestration",
    "container-deployment",
    "database-migration",
    "disaster-recovery",
    "feature-delivery-lifecycle",
    "improve-agent",
    "incident-response",
    "legacy-modernize",
    "ml-pipeline",
    "multi-stage-code-review",
    "plan-then-execute",
    "product-discovery-sprint",
    "release-governance",
    "security-hardening",
    "stability-lifecycle",
    "task-orchestration-review",
    "workflow-catalog",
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
    """Every skill document that is a workflow playbook.

    A playbook is recognised by its ``risk:`` key, not by its name. The
    names carry no namespace any more, so a name prefix would match
    nothing and every assertion built on this list would pass vacuously —
    a guard that cannot fail. ``risk:`` is on exactly these nineteen
    skills and on no other skill the loader reads.
    """
    found = []
    for path in _skill_files():
        try:
            frontmatter = _frontmatter(path)
        except AssertionError:
            continue
        if "risk" in frontmatter:
            found.append(path)
    return found


def _skill_files() -> list[Path]:
    """Every skill the loader would find in the project skill libraries.

    The loader reads ``.claude/skills`` and ``.agents/skills``, takes each
    one level deep, follows a symlinked skill directory to its target, and
    counts a skill that appears in both libraries once.
    ``Path.rglob`` descends into no symlinked directory, so it found only
    the real directories here — which is how the fourteen symlinked plugin
    skills escaped the guard.

    ``.claude/skills`` leads the order. The two copies of a duplicated
    skill are byte-identical, so the choice changes no assertion's
    outcome, and this order records a symlinked plugin skill at the path
    Claude Code loads it from, which keeps "one level under
    ``.claude/skills/``" meaning what it says.
    """
    found: dict[str, Path] = {}
    for library in SKILL_LIBRARY_DIRS:
        if not library.is_dir():
            continue
        for entry in sorted(library.iterdir()):
            skill_file = entry / "SKILL.md"
            if not entry.is_dir() or not skill_file.is_file():
                continue
            found.setdefault(entry.name, skill_file)
    return [found[name] for name in sorted(found)]


def _expected_skill_names() -> set[str]:
    """The skill names a discovery that follows symlinks would find.

    Computed with ``os.scandir`` and ``os.path.isfile`` — a different
    implementation from ``_skill_files`` on purpose, so a discovery that
    quietly narrows is caught here instead of quietly passing.
    """
    names: set[str] = set()
    for library in SKILL_LIBRARY_DIRS:
        if not os.path.isdir(library):
            continue
        with os.scandir(library) as entries:
            for entry in entries:
                if not entry.is_dir():
                    continue
                if os.path.isfile(os.path.join(entry.path, "SKILL.md")):
                    names.add(entry.name)
    return names


def _is_loadable_skill_name(name: str) -> bool:
    """Whether the skills loader accepts ``name`` as a skill name.

    The rule is the loader's own (``pydantic_ai_harness``'s
    ``_validate_name``): at most 64 lowercase letters or numbers joined by
    single hyphens, with no leading or trailing hyphen. It is mirrored
    here so a directory that cannot be loaded is caught by the test suite
    rather than by a harness that silently skips the skill.
    """
    return bool(
        name
        and len(name) <= 64
        and name == name.lower()
        and not name.startswith("-")
        and not name.endswith("-")
        and "--" not in name
        and all(character.isalnum() or character == "-" for character in name)
    )


def test_workflow_skills_are_present() -> None:
    """All nineteen playbooks live under ``.claude/skills`` now."""
    files = _workflow_skill_files()
    assert len(files) == len(WORKFLOW_SKILL_DIRECTORIES), (
        f"expected {len(WORKFLOW_SKILL_DIRECTORIES)} workflow skills, "
        f"found {len(files)}: {[str(f) for f in files]}"
    )


def test_workflow_skill_directories_are_the_pinned_set() -> None:
    """The playbook directories are exactly the pinned list.

    An extra directory, a missing one, or a renamed one all fail here.
    This is the guard the old pinned-name list was: the playbooks cannot
    come and go without the contract being updated with them.
    """
    found = {path.parent.name for path in _workflow_skill_files()}
    assert found == WORKFLOW_SKILL_DIRECTORIES, (
        "workflow skill directories drifted from the pinned list. "
        f"missing={sorted(WORKFLOW_SKILL_DIRECTORIES - found)} "
        f"unexpected={sorted(found - WORKFLOW_SKILL_DIRECTORIES)}"
    )


def test_skill_discovery_covers_every_library_skill() -> None:
    """The discovery finds every skill the loader's libraries hold.

    The count is not hard-coded. The expected set is computed here by a
    second implementation of the same rule, so a discovery that quietly
    narrows — the way ``rglob`` narrows past a symlinked directory — fails
    here instead of passing over a subset.
    """
    expected = _expected_skill_names()
    found = {path.parent.name for path in _skill_files()}
    assert found == expected, (
        "the skill discovery missed "
        f"{sorted(expected - found)} and invented {sorted(found - expected)}"
    )


# req: REQ-PAXADOPT-003
def test_every_skill_name_is_its_directory_name() -> None:
    """Every skill's ``name:`` is exactly its directory name.

    A skill's name is the invocation name, and the loader loads a skill
    only when the two agree. A name that differs is rejected outright
    ("must match its parent directory"), and a name that changes silently
    renames the invocation, which breaks every reference to it across the
    fleet. The namespace that used to live in the name lives in
    ``category:`` now.

    The rule is asserted over every skill in the directory, not only the
    playbooks: a general skill that breaks it is skipped by the loader
    just as silently, and its absence is just as hard to notice.
    """
    mismatched = []
    for path in _skill_files():
        try:
            frontmatter = _frontmatter(path)
        except AssertionError:
            continue
        name = str(frontmatter.get("name", ""))
        if name != path.parent.name:
            mismatched.append(f"{path.parent.name}: name is {name!r}")
    assert not mismatched, (
        "skill names drifted from their directory names: " + "; ".join(mismatched)
    )


def test_every_skill_directory_is_a_loadable_name() -> None:
    """Every skill's directory is a name the skills loader accepts.

    The loader's rule is on the name, and the directory is the name, so a
    directory outside its alphabet is skipped by that harness however its
    ``name:`` reads. ``WORKFLOW-CATALOG`` was one such directory.
    """
    invalid = [
        path.parent.name
        for path in _skill_files()
        if not _is_loadable_skill_name(path.parent.name)
    ]
    assert not invalid, f"skill directories the skills loader cannot load: {invalid}"


def test_every_workflow_skill_has_name_and_description() -> None:
    """Every playbook carries both frontmatter keys the loader needs."""
    files = _workflow_skill_files()
    assert len(files) == len(WORKFLOW_SKILL_DIRECTORIES), (
        f"expected {len(WORKFLOW_SKILL_DIRECTORIES)} workflow skills, "
        f"found {len(files)}"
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
    mismatched = []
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
