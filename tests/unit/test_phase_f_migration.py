"""Phase F migration cleanup verification tests.

Per docs/plans/2026-10-15-bifrost-gateway-wiring.md §5 Phase F exit
criteria. Each test asserts one of the four proof-assertion guarantees
that audit_bifrost_grep.py also enforces (these are the in-process
mirror of the shell-level grep checks; running both is the
"belt-and-suspenders" pattern for CI gates).
"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
MODELS_YAML = REPO_ROOT / "settings" / "models.yaml"


def test_models_yaml_bifrost_block_deleted() -> None:
    """The misplaced ``bifrost:`` block at models.yaml:103-107 is gone.

    Phase F replaces the structurally-misplaced block (outside the
    MahavishnuSettings envelope) with the proper mount on
    settings/mahavishnu.yaml → bifrost.* (Phase A). The model literal
    routing rules in the retired gateway's config template referenced the
    model name (``qwen3-8b-q4_k_m``); those were Bifrost-side routing
    rules, not settings.yaml fields, and Plan #9 Task 9 deleted the
    template with the rest of the control plane.
    """
    text = MODELS_YAML.read_text(encoding="utf-8")
    # The block is a 4-line stanza starting with "bifrost:" at column 0.
    # After Phase F, no such stanza should exist.
    assert not re.search(
        r"^bifrost:\s*$",
        text,
        re.MULTILINE,
    ), f"bifrost: block still present in {MODELS_YAML} (Phase F regression)"


def test_no_bifrost_base_url_references() -> None:
    """The pre-1.0 BIFROST env var is no longer read in production code.

    Pre-1.0 replace-not-extend (per
    feedback-no-backwards-compat-pre-1.0.md). The env var was
    the only read-side path into the Bifrost gateway before the
    MahavishnuSettings.bifrost mount (Phase A). With the mount in
    place, the env var is dead code.

    Excludes ``docs/`` (changelogs and historical docs may
    legitimately reference the deprecated env var) and
    ``tests/unit/test_phase_f_migration.py`` itself (the test
    mentions the env var in its assertions).
    """
    proc = subprocess.run(
        ["git", "ls-files"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    tracked = [p for p in proc.stdout.splitlines() if p.strip()]
    targets = [
        p
        for p in tracked
        if p.startswith(("settings/", "config/", "mahavishnu/"))
        and not p.endswith((".bak", ".bak.*", ".tmp"))
    ]
    offenders: list[str] = []
    for path in targets:
        full = REPO_ROOT / path
        if not full.is_file():
            continue
        try:
            text = full.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        # Match the retired bare name only. A plain substring search also
        # matched ``ONEIRIC_BIFROST_BASE_URL`` — oneiric's own operator-facing
        # override, which is a different, live variable that mahavishnu must
        # not read. Underscore is a word character, so a word boundary
        # excludes the prefixed form.
        if re.search(r"(?<![A-Za-z0-9_])BIFROST_BASE_URL", text):
            offenders.append(path)
    assert not offenders, (
        "BIFROST_BASE_URL still referenced in production files: " + ", ".join(offenders)
    )


@pytest.fixture(scope="module")
def audit_consumer_count() -> int:
    """Return the count of ``from mahavishnu.llm_gateway`` imports in mahavishnu/.

    Mirrors assertion_4 in audit_bifrost_grep.py. Phase B's Agno
    adapter changes are the canonical consumer; this test
    guards against an orphan regression (e.g. someone refactoring
    the import path and breaking the wiring without realizing it).
    """
    proc = subprocess.run(
        [
            "git",
            "ls-files",
            "mahavishnu/",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    count = 0
    for line in proc.stdout.splitlines():
        path = REPO_ROOT / line.strip()
        if not path.is_file() or not line.endswith(".py"):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        count += len(re.findall(r"from\s+mahavishnu\.llm_gateway", text))
    return count


def test_llm_gateway_has_zero_production_consumers(
    audit_consumer_count: int,
) -> None:
    """After the bifrost plan (2026-10-17) phases 2 + 3 land,
    ``mahavishnu.llm_gateway`` has zero production consumers in
    ``mahavishnu/`` — every LLM call site resolves the base URL
    through the oneiric ``BifrostLLMRouter`` directly (per
    REQ-BIFROST-005/007/008). The legacy
    ``mahavishnu.llm_gateway.client.ProtocolFamily`` and
    ``gateway_api_base`` helpers are deleted; the
    ``mahavishnu.llm_gateway`` package itself is scheduled for
    full removal in phase 7.

    The audit counts the regex pattern
    ``from\\s+mahavishnu\\.llm_gateway`` across tracked production
    Python files in ``mahavishnu/`` (changelogs and historical
    docs are excluded). ``test_phase_f_migration.py`` itself is
    excluded (the test's own assertions reference the module).

    Note: the test file's own docstring and the audit_consumer_count
    fixture still match the pre-Phase-2 invariant in spirit — they
    guard the *structural* state of the LLM routing surface. The
    direction of the assertion flipped from ``> 0`` (Phase B's
    ``_resolve_bifrost_base_url`` consumer) to ``== 0`` (Phase 2+3
    oneiric-router consolidation).
    """
    assert audit_consumer_count == 0, (
        f"Found {audit_consumer_count} production consumer(s) of "
        f"mahavishnu.llm_gateway in mahavishnu/ — Phase 2+3 of the "
        f"bifrost plan should have moved all LLM call sites to the "
        f"oneiric BifrostLLMRouter. The remaining consumers are "
        f"either regressions or missed migrations."
    )
