"""The requirements audit must SEE the markers this branch lands.

A requirement marker the audit's own regex does not match is worse than
no marker at all: the requirement reads as delivered, the audit stays
quiet, and the traceability is fictional. ``#: req: REQ-X`` looks like
a marker and is not one — the audit's pattern is ``#\\s*req:`` and the
``:`` breaks it.

These tests pin the marker syntax and the frontmatter declaration
together, because either one alone is not enough:

- a marker the audit cannot see makes the requirement a *phantom*
  (referenced in prose, invisible to the scanner);
- a declaration with no visible marker makes it an *orphan* (declared,
  never referenced) and takes the audit's exit code to 1.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[2]
PLAN_PATH = REPO_ROOT / "docs/plans/2026-11-01-control-plane-consolidation.md"
OPENHANDS_PATH = REPO_ROOT / "mahavishnu/workers/openhands.py"
CONTRACT_PATH = REPO_ROOT / "docs/decisions/wire-up-contract.md"
GREENBASE_PLAN_PATH = REPO_ROOT / "docs/plans/2026-11-22-fleet-green-baseline-repair.md"
RUNNER_PATH = REPO_ROOT / "scripts/fleet_baseline_verify.py"


@pytest.fixture(scope="module")
def audit() -> ModuleType:
    """The audit script, loaded from the repo root."""
    spec = importlib.util.spec_from_file_location(
        "audit_requirements", REPO_ROOT / "scripts/audit_requirements.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # ``dataclass`` resolves the defining module through ``sys.modules``,
    # so the module has to be registered before it is executed.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def runner() -> ModuleType:
    """The fleet baseline runner, loaded from the repo root."""
    spec = importlib.util.spec_from_file_location("fleet_baseline_verify", RUNNER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # ``dataclass`` resolves the defining module through ``sys.modules``,
    # so the module has to be registered before it is executed.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class TestTheMarkersAreVisible:
    def test_the_openhands_marker_is_detected_by_the_audit(self, audit: ModuleType):
        """REQ-C14's marker must be one the audit's scanner recognises."""
        refs = audit.extract_references([OPENHANDS_PATH])
        assert "REQ-C14" in {ref.requirement_id for ref in refs}

    def test_the_marker_is_a_plain_comment_not_a_sphinx_field(self):
        """The audit's pattern is ``#\\s*req:`` — a ``:`` after the ``#``
        breaks the match, so the marker is written plainly."""
        source = OPENHANDS_PATH.read_text(encoding="utf-8")
        marker_lines = [line for line in source.splitlines() if "req:" in line.lower()]
        assert marker_lines, "the openhands worker must carry a requirement marker"
        for line in marker_lines:
            assert "#:" not in line, (
                f"'#: req:' is not the audit's marker syntax: {line!r}"
            )


class TestTheDeclarationsAreVisible:
    def test_req_c14_is_declared_in_the_plan_frontmatter(self, audit: ModuleType):
        """A declared requirement with no visible marker is an orphan, and
        the audit's exit code goes to 1 with it."""
        decls = audit.extract_declarations([PLAN_PATH])
        declared = {decl.requirement_id for decl in decls}
        assert "REQ-C14" in declared

    def test_req_c02_is_still_declared(self, audit: ModuleType):
        """The narrowing rule is one requirement per phase, not one
        requirement per plan — the phase that landed REQ-C02's marker
        keeps it declared."""
        decls = audit.extract_declarations([PLAN_PATH])
        declared = {decl.requirement_id for decl in decls}
        assert "REQ-C02" in declared


class TestTheConventionIsDocumented:
    def test_the_stamping_convention_is_written_in_the_contract(self) -> None:
        """The convention the markers follow is written down, not folklore.

        The marker syntax the tests above pin is only half the rule. The
        other half — what ``implementation_repo`` asserts, where a marker
        goes, what a requirement with no code site must do instead, and the
        difference between a missing clone and a missing marker — lives in
        ``docs/decisions/wire-up-contract.md`` §5. If the contract loses it,
        the markers become a private dialect: the audit still counts them,
        and no one else can follow the rule.

        # req: REQ-XSTAMP-004 — the stamping convention is written down in the
        fleet's contract (docs/decisions/wire-up-contract.md §5).
        """
        contract = CONTRACT_PATH.read_text(encoding="utf-8")
        # The contract is prose, and prose gets rewrapped by the markdown
        # formatter, so compare on whitespace-normalised text.
        flat = " ".join(contract.split())

        assert "implementation_repo: <name>" in flat, (
            "the contract must state what the implementation_repo field asserts"
        )
        assert "# req: REQ-" in flat, (
            "the contract must show the marker shape the audit scans for"
        )
        assert "On the **test** where one exists" in flat, (
            "the contract must say a marker goes on the test, not the source"
        )
        assert "must not declare `implementation_repo` at all" in flat, (
            "the contract must say a requirement with no code site must not "
            "declare implementation_repo"
        )
        assert "Two failure modes, two buckets" in flat, (
            "the contract must separate a missing clone from a missing marker"
        )


class TestAProcessRuleNamesACheckableAnchor:
    """A process-shaped requirement has no line of code to stamp.

    ``REQ-GREENBASE-002`` — "the green baseline is measured one repo at a
    time" — is the fleet's one process rule. The convention in
    ``docs/decisions/wire-up-contract.md`` §5 says a requirement with no code
    site must not declare ``implementation_repo`` at all, because a marker
    that asserts nothing is worse than the gap it fixes. There is a third
    way out of that bind, and this is it: the requirement names an ANCHOR —
    a file the audit can actually check.
    """

    def test_the_declaration_names_an_anchor_the_audit_can_check(
        self, audit: ModuleType
    ) -> None:
        """The declaration must name a file, and that file must be one the
        audit reads.

        Both halves matter. A declaration that names only a repo leaves the
        operator with nothing to point at: the audit confirms a requirement
        by finding its id in a ``.py`` file, and a repo name does not say
        which file. And an anchor the audit never reads is exactly the
        "marker that asserts nothing" the convention warns about — so the
        anchor has to carry the id the audit scans for.

        # req: REQ-XSTAMP-002 — a process-shaped requirement names an anchor
        # the audit can actually check.
        """
        frontmatter = audit.parse_frontmatter(GREENBASE_PLAN_PATH)
        assert frontmatter is not None, "the green-baseline plan has frontmatter"
        requirements = frontmatter.get("requirements") or []
        declaration = next(
            item for item in requirements if item.get("id") == "REQ-GREENBASE-002"
        )
        anchor = declaration.get("anchor")
        assert anchor, (
            "a process-shaped requirement must name the anchor the audit "
            "checks; a repo name alone does not say which file"
        )
        anchor_path = REPO_ROOT / str(anchor)
        assert anchor_path.is_file(), f"the named anchor {anchor} must exist"
        references = audit.extract_references([anchor_path])
        assert "REQ-GREENBASE-002" in {
            reference.requirement_id for reference in references
        }, "the anchor must carry the id the audit looks for"

    def test_the_anchor_refuses_a_concurrent_run(
        self,
        runner: ModuleType,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The anchor's own check must fire when the rule is violated.

        "One repo at a time" is enforced by the runner's exclusive
        whole-run lock: a second invocation is refused outright rather than
        queued behind the first. If that lock is ever weakened to a
        blocking one, the rule stops being enforced — and this test is what
        says so.
        """
        monkeypatch.setattr(runner, "LOCK_PATH", tmp_path / "fleet_baseline.lock")
        handle = runner.acquire_lock()
        try:
            with pytest.raises(SystemExit):
                runner.acquire_lock()
        finally:
            handle.close()
