"""Unit tests for the Phase 3-5 patterns of the external-skill-pattern port.

Phases 3-5 absorb review and design heuristics as instruction rather than
code, so these tests pin the surfaces a harness actually loads: each pattern
must be present in ``.agents/`` (the Pax source of truth) and in the
``.claude/`` mirror where that copy exists. A pattern lost in one copy is a
harness that silently stops applying it.

These patterns carry no requirement IDs — the plan's declared requirements
cover the Phase 1 drift gate and the Phase 2 finding gate — so the tests are
the one assertion per pattern the plan's Integration Contracts name.
"""

from __future__ import annotations

from pathlib import Path
import re

REPO_ROOT = Path(__file__).resolve().parents[2]

FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)

CODE_REVIEW = "skills/multi-stage-code-review/SKILL.md"
COMPLIANT_CODE = "skills/crackerjack-compliant-code/SKILL.md"
QUALITY_STRATEGIST = "agents/quality-strategist.md"
SECURITY_AUDITOR = "agents/security-auditor.md"
API_SECURITY = "agents/api-security-specialist.md"
AUTH_SPECIALIST = "agents/authentication-specialist.md"
PLAN_TEMPLATE = "docs/plans/TEMPLATE.md"
SPEC_TEMPLATE = "docs/specs/TEMPLATE.md"
FRONTEND_DESIGN = ".pax/home-assets/skills/frontend-design/SKILL.md"


def _text(rel: str) -> str:
    path = REPO_ROOT / rel
    assert path.is_file(), f"missing surface: {path}"
    return path.read_text(encoding="utf-8")


def _flatten(text: str) -> str:
    """Collapse whitespace so a phrase split across a markdown line wrap
    still matches."""
    return re.sub(r"\s+", " ", text)


def _both_copies(rel: str) -> list[str]:
    return [_flatten(_text(f".agents/{rel}")), _flatten(_text(f".claude/{rel}"))]


class TestTwoAxisReview:
    """Phase 3 — review the diff on Standards and Spec axes."""

    def test_both_copies_name_both_axes(self) -> None:
        for text in _both_copies(CODE_REVIEW):
            assert "## Standards" in text
            assert "## Spec" in text

    def test_both_copies_pin_the_comparison_point(self) -> None:
        for text in _both_copies(CODE_REVIEW):
            assert "git diff <fixed>...HEAD" in text

    def test_both_copies_skip_the_spec_axis_without_a_spec(self) -> None:
        for text in _both_copies(CODE_REVIEW):
            assert "Skip the Spec axis when no spec exists" in text


class TestFreshReaderBar:
    """Phase 4 — design documents meet a fresh-reader acceptance bar."""

    def test_plan_template_carries_the_bar(self) -> None:
        text = _flatten(_text(PLAN_TEMPLATE))
        assert "Fresh-reader acceptance bar" in text
        assert "fresh reader" in text

    def test_spec_template_exists_and_is_conformant(self) -> None:
        text = _text(SPEC_TEMPLATE)
        match = FRONTMATTER_RE.match(text)
        assert match is not None, "spec template must open with frontmatter"
        frontmatter = match.group(1)
        for key in (
            "status",
            "role",
            "kind",
            "date",
            "last_reviewed",
            "topic",
            "title",
        ):
            assert re.search(rf"^{key}:", frontmatter, re.MULTILINE), key
        assert re.search(r"^kind:\s*template\s*$", frontmatter, re.MULTILINE)
        assert "Fresh-reader acceptance bar" in _flatten(text)

    def test_frontend_design_forbids_fabricated_metrics(self) -> None:
        text = _flatten(_text(FRONTEND_DESIGN))
        assert "No fabricated metrics" in text
        assert "Never invent numbers" in text
        assert "placeholder data" in text

    def test_frontend_design_has_a_pre_emit_critique(self) -> None:
        text = _flatten(_text(FRONTEND_DESIGN))
        assert "pre-emit critique" in text


class TestQualityPatterns:
    """Phase 5 — constraints, cheap-first ordering, change size, deprecation."""

    def test_quality_strategist_names_constraints_artefact(self) -> None:
        for text in _both_copies(QUALITY_STRATEGIST):
            assert "CONSTRAINTS.md" in text

    def test_quality_strategist_orders_checks_cheap_first(self) -> None:
        for text in _both_copies(QUALITY_STRATEGIST):
            assert "cheap-first" in text

    def test_compliant_code_has_change_size_heuristic(self) -> None:
        for text in _both_copies(COMPLIANT_CODE):
            assert "~100 lines" in text

    def test_compliant_code_has_complexity_ceiling(self) -> None:
        for text in _both_copies(COMPLIANT_CODE):
            assert "complexity ceiling" in text.lower()
            assert "Function complexity: 15" in text

    def test_compliant_code_has_deprecation_tiers(self) -> None:
        for text in _both_copies(COMPLIANT_CODE):
            assert "Deprecation Tiers" in text
            assert "Mandatory" in text
            assert "Advisory" in text


class TestSecurityPatterns:
    """Phase 5 — variant analysis and fail-open/fail-secure defaults."""

    def test_security_auditor_requires_variant_analysis(self) -> None:
        for text in _both_copies(SECURITY_AUDITOR):
            assert "Variant analysis" in text
            assert "same pattern" in text

    def test_api_security_specialist_requires_variant_analysis(self) -> None:
        for text in _both_copies(API_SECURITY):
            assert "variant analysis" in text.lower()

    def test_security_auditor_checks_fail_open_defaults(self) -> None:
        for text in _both_copies(SECURITY_AUDITOR):
            assert "fail-open" in text
            assert "fail-secure" in text

    def test_authentication_specialist_checks_fail_open_defaults(self) -> None:
        for text in _both_copies(AUTH_SPECIALIST):
            assert "fail-open" in text
            assert "fail-secure" in text
