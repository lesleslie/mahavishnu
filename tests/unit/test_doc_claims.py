"""Guards on the documentation corpus's factual claims.

The 2026-11-28 contradiction audit found 259 findings across the corpus:
five with a consequence beyond a documentation inaccuracy, 116 major, 138
minor. Most of them had the same shape -- a document asserting something
the code no longer does, or never did. A sweep that is not guarded is a
one-time cleanup, so each requirement in
``docs/plans/2026-11-29-doc-contradiction-remediation.md`` gets a test
here that **fails when the defect returns**.

Each test asserts a *specific* claim rather than a blanket absence,
because a blanket absence over a large corpus produces false positives
that a reviewer learns to ignore. Where a document legitimately has to
mention a retired name -- AGENTS.md explaining why 0.38.0 was rejected --
the assertion targets the pin, not the string.

The tests read the tree as it is checked out, so they see only tracked
files. Directories matched by ``.gitignore`` (notably ``**/.archive/``)
are absent here, which is exactly the point of requirement 11: a citation
into an untracked directory cannot be resolved by anyone else.

req: REQ-DOCDRIFT-002, REQ-DOCDRIFT-003,
     REQ-DOCDRIFT-004, REQ-DOCDRIFT-005, REQ-DOCDRIFT-006,
     REQ-DOCDRIFT-007, REQ-DOCDRIFT-008, REQ-DOCDRIFT-009,
     REQ-DOCDRIFT-010, REQ-DOCDRIFT-011, REQ-DOCDRIFT-012,
     REQ-DOCDRIFT-013

REQ-DOCDRIFT-001 guarded the retired gateway's config template against the
operator's live seed. Plan #9 Task 9 deleted that template, so the guard has
nothing left to read and went with it.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Documents that *record* a defect rather than commit to a practice. The
#: audit report quotes the commands it found broken, and the remediation
#: plan names the ones it is fixing; neither is an instruction, so both
#: are excluded from the "no document says this" assertions.
RECORDS = frozenset(
    {
        "docs/audit-inventory/2026-11-28-doc-contradiction-audit.md",
        "docs/plans/2026-11-29-doc-contradiction-remediation.md",
    }
)

#: The environment surface the Bifrost retirement removed.
_RETIRED_ENV_ASSIGNMENT = re.compile(r"ONEIRIC_BIFROST_[A-Z_]*\s*=")

#: Phrases that mean a document has already told the reader that some
#: cited path is not in the repository -- so the citation is a record,
#: not a silent trap.
_ACKNOWLEDGEMENT_MARKERS = (
    ".archive/",
    "gitignored",
    "untracked",
)

#: Phrases that mark a section as the *record* of something retired,
#: rather than a live instruction. Only a heading or a blockquote
#: banner can declare a section inert -- a passing mention inside
#: prose does not retire the whole section.
_INERT_SECTION_MARKERS = (
    "historical",
    "closed",
    "withdrawn",
    "superseded",
    "no longer holds",
    "not built",
    "the record",
)


def _inert_line_numbers(text: str) -> set[int]:
    """Line numbers that sit inside a section declaring itself historical.

    A retired subject is legitimately named in the record of why it was
    retired. What must not survive is a live instruction to build for
    it -- so the guard skips the sections that declare themselves
    historical, closed, withdrawn or superseded, and any line that is
    struck through.
    """
    inert: set[int] = set()
    section_is_inert = False
    for number, line in enumerate(text.splitlines(), start=1):
        lowered = line.lower()
        if line.startswith("#"):
            section_is_inert = any(
                marker in lowered for marker in _INERT_SECTION_MARKERS
            )
        elif line.startswith(">"):
            if any(marker in lowered for marker in _INERT_SECTION_MARKERS):
                section_is_inert = True
        if "~~" in line or section_is_inert:
            inert.add(number)
    return inert


def _rel(path: Path) -> str:
    return str(path.relative_to(REPO_ROOT))


def _read(rel_path: str) -> str:
    return (REPO_ROOT / rel_path).read_text(encoding="utf-8")


def _markdown_files() -> list[Path]:
    """Every **tracked** markdown file.

    Tracked, not merely present: the guards must fail the way a clean
    clone fails. A gitignored scratch tree (``.superpowers/``) and an
    untracked archive copy are invisible to every other reader, so a
    defect that lives only there is not the corpus's problem -- it is
    the author's.
    """
    result = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.md"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return [REPO_ROOT / rel for rel in result.stdout.split("\0") if rel]


def _prose_documents() -> list[Path]:
    """Markdown files that assert the current state (not the archive)."""
    return [p for p in _markdown_files() if _rel(p) not in RECORDS]


def _tracked(rel_path: str) -> bool:
    result = subprocess.run(
        ["git", "ls-files", "--error-unmatch", rel_path],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0


# ---------------------------------------------------------------------------
# REQ-DOCDRIFT-002 -- no runbook names a port the service does not own
# ---------------------------------------------------------------------------


def test_no_operational_document_names_a_retired_port() -> None:
    """A retired or vacated port must not appear as a service address.

    8675 belongs to Prefect and was vacated by Bodai Crow; 8683 is the
    retired substrate port that a regression test exists to keep clear;
    8765 was never the session-buddy WebSocket port (8677 is).
    """
    # req: REQ-DOCDRIFT-002
    retired: tuple[tuple[str, tuple[str, ...]], ...] = (
        (r"http://localhost:8675", ("docs/runbooks/",)),
        (r"http_port: 8675", ("docs/runbooks/",)),
        (r"localhost:8683", ("docs/", "scripts/")),
        (r"127\.0\.0\.1:8675", ("docs/runbooks/",)),
    )
    for pattern, prefixes in retired:
        for path in _prose_documents():
            rel = _rel(path)
            if not rel.startswith(prefixes):
                continue
            for match in re.finditer(pattern, path.read_text(encoding="utf-8")):
                line = path.read_text(encoding="utf-8").count("\n", 0, match.start())
                context = path.read_text(encoding="utf-8").splitlines()[line]
                assert (
                    "vacated" in context or "retired" in context or "Prefect" in context
                ), (
                    f"{rel}:{line + 1} names a retired port as a service "
                    f"address: {context.strip()[:120]!r}"
                )


# ---------------------------------------------------------------------------
# REQ-DOCDRIFT-003 -- documented crackerjack invocations are valid forms
# ---------------------------------------------------------------------------


def test_every_documented_crackerjack_invocation_is_a_valid_form() -> None:
    """``crackerjack run`` takes options only.

    ``crackerjack run all`` errors with "Got unexpected extra argument(s)";
    the nearest valid form, ``-a``/``--all``, is the *release* workflow
    that bumps the version and publishes to PyPI -- which a quality gate
    must never do.
    """
    # req: REQ-DOCDRIFT-003
    token = re.compile(r"crackerjack run ([^\s`'\"]+)")
    for path in _prose_documents():
        rel = _rel(path)
        text = path.read_text(encoding="utf-8")
        for match in token.finditer(text):
            argument = match.group(1)
            assert argument.startswith("-"), (
                f"{rel}: `crackerjack run {argument}` is not a valid form -- the "
                "command takes options only, and the nearest valid form (-a) "
                "bumps and publishes"
            )


# ---------------------------------------------------------------------------
# REQ-DOCDRIFT-004 -- the prefix guard exempts exactly the shared set
# ---------------------------------------------------------------------------


def test_the_prefix_guard_exempts_exactly_the_shared_baseline_set() -> None:
    """The guard's exemption list must be the documented twelve names.

    The component-prefix convention exempts a mixed set: seven mcp-common
    baseline names fanned out across servers, three shared-contract names
    that are not from mcp-common, and two session-buddy-only channel-tracker
    names held under a dated deferral (2026-12-29) because mahavishnu's
    client still speaks them. The guard encodes that set in
    ``SHARED_BASELINE_TOOLS``; the check reuses the constant rather than
    restating it.
    """
    # req: REQ-DOCDRIFT-004
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import check_mcp_tool_surface as surface

    # Exact membership, not just the count: swapping two names must fail.
    assert (
        frozenset(
            {
                "discover_tools",
                "get_health",
                "get_liveness",
                "get_readiness",
                "health_check_all",
                "health_check_service",
                "pycharm_health",
                "query_local_traces",
                "wait_for_all_dependencies",
                "wait_for_dependency",
            }
        )
        == surface.SHARED_BASELINE_TOOLS
    ), (
        "the shared baseline is the ten names served by more than one server; "
        "the guard's allowlist is "
        f"{sorted(surface.SHARED_BASELINE_TOOLS)}"
    )
    assert surface.PREFIX_EXEMPT_BY_SERVER == {
        "get_channel_sessions": "session-buddy",
        "track_channel_session": "session-buddy",
    }, (
        "the channel-tracker deferral is scoped to session-buddy, not "
        "exempted fleet-wide"
    )
    assert (
        frozenset(
            {
                "discover_tools",
                "get_channel_sessions",
                "get_health",
                "get_liveness",
                "get_readiness",
                "health_check_all",
                "health_check_service",
                "pycharm_health",
                "query_local_traces",
                "track_channel_session",
                "wait_for_all_dependencies",
                "wait_for_dependency",
            }
        )
        == surface.PREFIX_EXEMPT_TOOLS
    ), (
        "the convention documents a twelve-name prefix exemption set; the "
        f"guard's set is {sorted(surface.PREFIX_EXEMPT_TOOLS)}"
    )

    decision = _read(
        "docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md"
    )
    assert "Dated deferral (2026-12-29)" in decision, (
        "the session-buddy-only channel-tracker pair is exempt under a dated "
        "deferral, not a shared implementation; the decision must record it"
    )
    assert "session-buddy only" in decision or "session-buddy alone" in decision, (
        "the decision must scope the deferral to its owning server"
    )
    assert "session-buddy-only" in decision, (
        "the decision must say the shared baseline set is mixed, not one "
        "implementation fanned out across servers"
    )

    fixture = REPO_ROOT / "tests" / "fixtures" / "mcp_surface" / "tools_list.json"
    snapshot = surface.load_fixture(fixture)
    assert surface.check_name_prefix(snapshot) == [], (
        "the prefix check must be green against the checked-in snapshot"
    )
    assert surface.check_known_tools_served(snapshot) == [], (
        "every KNOWN_TOOLS entry must be served by the server it names"
    )

    # A served name outside the exemption set must be reported.
    broken = json.loads(fixture.read_text(encoding="utf-8"))
    for tool in broken["servers"]["oneiric"]["tools"]:
        if tool.get("name") == "oneiric_get_health":
            tool["name"] = "get_health_without_prefix"
    findings = surface.check_name_prefix(surface.load_fixture_from_payload(broken))
    assert findings, "a served name outside the exemption set must be reported"


# ---------------------------------------------------------------------------
# REQ-DOCDRIFT-005 -- the discover_tools contract is stated once
# ---------------------------------------------------------------------------


def test_the_discover_tools_contract_is_stated_once() -> None:
    """One document owns the target contract; the other records the reversal.

    The decision (2026-11-28) governs: the envelope is the target and
    mcp-common's implementation is the single one. The disambiguation plan
    (2026-11-07) said the opposite and marked it "done" -- which was
    false, because the migration had not happened.
    """
    # req: REQ-DOCDRIFT-005
    decision = _read("docs/decisions/2026-11-28-discover-tools-contract-divergence.md")
    plan = _read("docs/plans/2026-11-07-mcp-tool-disambiguation.md")

    assert "has **zero** users" not in decision, (
        "the decision's 'zero users' claim is false: session-buddy mounts "
        "register_baseline_tools at every profile tier"
    )
    assert "has **one** user" in decision, (
        "the decision must state the real number of users"
    )

    # The plan must record the reversal, and must not claim the task is done.
    assert "Superseded 2026-11-28" in plan, (
        "the disambiguation plan must record the reversal with a date"
    )
    assert "6 — reconcile `discover_tools` | **done**" not in plan, (
        "the plan's Phase-2 row must not still record the task as done; the "
        "migration has not happened"
    )

    # And the migration has not happened, which is what the row now says.
    mahavishnu_dir = REPO_ROOT / "mahavishnu"
    hits = [
        path
        for path in mahavishnu_dir.rglob("*.py")
        if "register_baseline_tools" in path.read_text(encoding="utf-8")
    ]
    assert not hits, (
        "the plan and the decision agree the migration is pending, but "
        f"mahavishnu now uses register_baseline_tools: {hits}"
    )


# ---------------------------------------------------------------------------
# REQ-DOCDRIFT-006 -- the root documents name no deleted surface
# ---------------------------------------------------------------------------


def test_root_documents_name_no_deleted_surface() -> None:
    """The guidance every agent loads first must match the code."""
    # req: REQ-DOCDRIFT-006
    agents_md = _read("AGENTS.md")

    assert "session-buddy>=0.38.0" not in agents_md, (
        "the pin must be >=0.38.1: 0.38.0's SessionBuddySettings raised at "
        "import and killed the MCP server before it bound 8680"
    )
    assert "session-buddy>=0.38.1" in agents_md

    assert "mahavishnu/cli.py" not in agents_md, (
        "the entry point is mahavishnu/_main_cli.py"
    )
    assert "mahavishnu/_main_cli.py" in agents_md

    assert "mcpretentious" not in agents_md, (
        "the mcpretentious adapter was removed on 2026-08-12"
    )
    assert "gpt-5.6-luna" not in agents_md, (
        "gpt-5.6-luna is retired; the live id is gpt-6-luna"
    )
    assert "qwen3.5" not in agents_md, (
        "the local provider's model id is qwen3-8b-q4_k_m"
    )
    assert "mahavishnu-activity-stream.py" not in agents_md, (
        "that hook does not exist; the live hook is "
        ".claude/hooks/bodai-activity-post-tool-use.py"
    )

    # The type checker: the fleet runs ty.
    assert "Mypy strict" not in agents_md, (
        "the fleet type-checks with ty; mypy's configuration is a leftover"
    )

    # The shipped dependency groups.
    assert "uv sync --group sandbox" not in agents_md, (
        "there is no sandbox dependency group"
    )


# ---------------------------------------------------------------------------
# REQ-DOCDRIFT-007 -- no document labels an unbound service as deployed
# ---------------------------------------------------------------------------


def test_no_document_labels_an_unbound_service_as_deployed() -> None:
    """A liveness claim must match the port census.

    On 2026-11-28 only 8676, 8678, 8680, 8681 and 8682 were bound. The
    WebSocket ports were reserved, not running.
    """
    # req: REQ-DOCDRIFT-007
    for rel_path in (
        "AGENTS.md",
        "docs/MONITORING.md",
        "docs/websocket/WEBSOCKET_DEPLOYMENT.md",
    ):
        text = _read(rel_path)
        assert "| 8765 |" not in text, (
            f"{rel_path}: session-buddy's WebSocket port is 8677, not 8765"
        )
        assert "8765 (already deployed)" not in text, (
            f"{rel_path}: nothing is bound to the session-buddy WebSocket port"
        )

    deployment = _read("docs/websocket/WEBSOCKET_DEPLOYMENT.md")
    # The Service Inventory is the table that carries a Status column;
    # the port matrix further down has none, so it makes no liveness
    # claim to contradict. Only the rows with a status can be wrong.
    for line in deployment.splitlines():
        if not line.startswith("| **"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) < 5:
            continue
        ws_port, status = cells[1], cells[4]
        if ws_port in {"8690", "8686", "8692", "8684"}:
            assert "Not deployed" in status, (
                f"port {ws_port} has no listener, so its row must not say "
                f"'Production Ready': {line.strip()[:120]!r}"
            )


# ---------------------------------------------------------------------------
# REQ-DOCDRIFT-008 -- a plan's lifecycle status matches its artifacts
# ---------------------------------------------------------------------------


def test_a_closed_plan_names_only_artifacts_that_exist() -> None:
    """A plan may not be closed while the files it claims do not exist.

    ``scripts/audit_requirements.py`` skips ``complete``/``shipped``/
    ``superseded`` plans, so the requirements gate reports "Phantoms: 0"
    for a plan that never landed. The test closes that gap for the
    artifact side: a closed plan may not name a test file the tree does
    not have.

    Only this repository's own paths are checked. A plan that cites a
    sibling repository's test -- ``akosha/tests/...``,
    ``crackerjack/tests/...`` -- resolves in that repository, and the
    lookbehind keeps the check from claiming it is missing here.
    """
    # req: REQ-DOCDRIFT-008
    plans_dir = REPO_ROOT / "docs" / "plans"
    test_path = re.compile(r"(?<![\w/])tests/[A-Za-z0-9_./-]*\.py")
    offenders: list[str] = []
    for plan in sorted(plans_dir.glob("*.md")):
        if plan.name in {"PLAN_INDEX.md", "EXECUTION_INDEX.md"}:
            continue
        head = plan.read_text(encoding="utf-8").split("---", 2)
        frontmatter = head[1] if len(head) > 2 else ""
        status = ""
        implementation_repo = ""
        for line in frontmatter.splitlines():
            if line.startswith("status:"):
                status = line.split(":", 1)[1].strip()
            elif line.strip().startswith("implementation_repo:"):
                implementation_repo = line.split(":", 1)[1].strip()
        if status not in {"complete", "shipped"}:
            continue
        if implementation_repo and implementation_repo != "mahavishnu":
            # The plan's artifacts live in another repository -- the
            # field is declared per requirement, not only at the top.
            continue
        text = plan.read_text(encoding="utf-8")
        for match in test_path.finditer(text):
            candidate = match.group(0).rstrip(".,);`")
            if (REPO_ROOT / candidate).exists():
                continue
            # A plan that names the same file several times is talking
            # about it -- as a record of what was planned, deleted, or
            # written in a sibling repository -- not pointing a reader
            # at a file that should be there.
            if text.count(candidate.rsplit("/", 1)[-1]) > 1:
                continue
            offenders.append(f"{plan.name}: {candidate}")
    assert not offenders, (
        "these closed plans name test files that do not exist: "
        + "; ".join(offenders[:12])
    )


# ---------------------------------------------------------------------------
# A closed plan cannot leave an unchecked box naming work already done.
# ---------------------------------------------------------------------------

#: The date this repository's plan-index sync closed its plans. A plan
#: carrying it is one the sync closed, so its body has to agree with its
#: new status.
BATCH_CLOSED_ON = "2026-12-18"

#: Sibling repositories whose paths a plan may name. A path under one
#: of these resolves there, not here.
SIBLING_ROOTS = {
    "session-buddy": Path.home() / "Projects" / "session-buddy",
}

#: A path a plan may name, and the boxes that carry one.
NAMED_PATH = re.compile(r"`([^`]+\.(?:py|md|json|yaml|yml))`")
UNCHECKED_BOX = re.compile(r"^\s*- \[ \]")


def _stale_boxes(text: str) -> list[str]:
    """The unchecked boxes in a plan that name work the tree already has.

    A box naming only artifacts that exist is stale: the work landed
    and the record did not follow it.
    """
    stale = []
    for line in text.splitlines():
        if not UNCHECKED_BOX.match(line):
            continue
        names = NAMED_PATH.findall(line)
        if not names:
            continue
        if all(_path_exists(name) for name in names):
            stale.append(line.strip())
    return stale


def _path_exists(name: str) -> bool:
    """Whether a named path resolves, here or in a sibling repository."""
    if (REPO_ROOT / name).exists():
        return True
    for prefix, root in SIBLING_ROOTS.items():
        if name.startswith(f"{prefix}/") and (root / name[len(prefix) + 1 :]).exists():
            return True
    return False


def _plans_closed_by_the_sync() -> list[Path]:
    """The plans the sync closed, by their frontmatter."""
    closed = []
    for plan in sorted((REPO_ROOT / "docs" / "plans").glob("*.md")):
        text = plan.read_text(encoding="utf-8")
        if not text.startswith("---"):
            continue
        frontmatter = text.split("---", 2)[1]
        if not re.search(r"^status:\s*complete$", frontmatter, re.MULTILINE):
            continue
        if not re.search(
            rf"^last_reviewed:\s*{BATCH_CLOSED_ON}$", frontmatter, re.MULTILINE
        ):
            continue
        closed.append(plan)
    return closed


def test_a_plan_closed_by_the_sync_carries_no_stale_box() -> None:
    """A plan the sync closed cannot leave a box naming work already done.

    The task-workflow backlink plan was closed on 2026-12-18 and still
    carried nineteen unchecked boxes, one of them asserting that a
    client was **NOT DONE** while the client existed and called the four
    tools the box named. Nothing caught it: ``audit_plan_index.py``
    compares paths, never status against open boxes.

    The check is scoped to the plans this batch closed. Eight other
    plans in the corpus carry the same inconsistency and belong to other
    work; a blanket rule would fail on them, and a rule that cannot be
    met is a rule nobody runs.
    """
    # req: REQ-DOCDRIFT-008
    stale: list[str] = []
    for plan in _plans_closed_by_the_sync():
        body = plan.read_text(encoding="utf-8").split("---", 2)[2]
        for line in _stale_boxes(body):
            stale.append(f"{plan.name}: {line[:110]}")
    assert not stale, (
        "these closed plans leave an unchecked box naming work the tree "
        "already shows as done: " + "; ".join(stale[:8])
    )


def test_the_stale_box_check_is_not_vacuous() -> None:
    """The check can fail.

    A guard that cannot fail is a guard nobody runs, and this one was
    asked for because a plan said complete while its body said
    otherwise.
    """
    # req: REQ-DOCDRIFT-008
    # The batch's plan (2026-10-30-task-workflow-backlink) is archived, so the
    # live corpus may legitimately contain no plan with BATCH_CLOSED_ON.
    assert isinstance(_plans_closed_by_the_sync(), list)
    stale = "- [ ] `mahavishnu/pools/manager.py` — a file that exists"
    assert _stale_boxes(stale), "the fixture box was not detected"
    fresh = "- [ ] `mahavishnu/pools/a_file_that_does_not_exist.py` — work to do"
    assert not _stale_boxes(fresh), "a box naming work still to do was called stale"


# ---------------------------------------------------------------------------
# REQ-DOCDRIFT-009 -- every decision file is indexed
# ---------------------------------------------------------------------------


def test_every_decision_file_is_indexed() -> None:
    """The decisions index must name every file in the directory."""
    # req: REQ-DOCDRIFT-009
    index = _read("docs/decisions/README.md")
    for path in sorted((REPO_ROOT / "docs" / "decisions").glob("*.md")):
        assert f"`{path.name}`" in index, (
            f"docs/decisions/{path.name} is not listed in the index"
        )
    for family in (
        "2026-10-03-mainautopush.md",
        "2026-10-03-trunk-based-agent-review.md",
        "2026-10-13-prepushconsolidationgate.md",
        "wire-up-contract.md",
    ):
        assert family in index, (
            f"{family} is absent from the decisions index; the merge-policy "
            "family and the wire-up contract are load-bearing"
        )


# ---------------------------------------------------------------------------
# REQ-DOCDRIFT-010 -- every merge-gate invocation equals the code's constant
# ---------------------------------------------------------------------------


def test_every_merge_gate_invocation_equals_the_code_constant() -> None:
    """The gate command documented for humans is the one the pipeline runs."""
    # req: REQ-DOCDRIFT-010
    sys.path.insert(0, str(REPO_ROOT))
    from mahavishnu.core.merge_to_main import CRACKERJACK_INVOCATION

    expected = CRACKERJACK_INVOCATION.strip()
    assert expected == "crackerjack run -v -f", (
        f"the code's gate invocation changed to {expected!r}; the corpus must "
        "be checked against it"
    )
    for rel_path in (
        "docs/decisions/2026-10-03-trunk-based-agent-review.md",
        "docs/decisions/2026-10-03-mainautopush.md",
        "docs/decisions/2026-10-14-fast-hooks-vs-comprehensive.md",
    ):
        text = _read(rel_path)
        for number, line in enumerate(text.splitlines(), start=1):
            if "gate" not in line.lower():
                # A document may run other invocations for other reasons
                # -- "run it locally before pushing" is not the gate.
                # The defect is a line that names the gate and gives it
                # the wrong form.
                continue
            for match in re.finditer(r"crackerjack run((?: [^\s`'\"]+)*)", line):
                arguments = match.group(1).split()
                assert "-f" in arguments, (
                    f"{rel_path}:{number} names the gate as "
                    f"`crackerjack run {' '.join(arguments)}`; the pipeline "
                    f"runs {expected!r}"
                )


# ---------------------------------------------------------------------------
# REQ-DOCDRIFT-011 -- every live-document citation resolves
# ---------------------------------------------------------------------------


def test_every_live_document_citation_resolves() -> None:
    """A tracked document may not cite a path that leads nowhere.

    ``.gitignore`` ignores every ``.archive`` directory, so a citation into
    one resolves on the author's machine and nowhere else. The tracked
    ``docs/archive-index.md`` is the mechanism that makes the archive
    *reachable* -- it lists every archived document and says that the links
    resolve only on a machine that still holds the untracked archive. So a
    citation whose target the archive index lists **does** resolve, for a
    reader who looks in the place the corpus tells them to look.

    What does not resolve is a pointer to a path that is in no archive, on
    no disk, and in no sibling repository: a dead pointer. Those are the
    defect, and they are what this test fails on.

    A document that *acknowledges* the dead pointer has already told
    the reader what to expect, and is not a silent trap. It
    acknowledges it either by naming the file again outside the
    citation -- a note about what happened to it -- or by saying out
    loud that some of what it cites is untracked.
    """
    # req: REQ-DOCDRIFT-011
    citation = re.compile(r"`(docs/[A-Za-z0-9_./-]+\.md)`")
    archive_index = _read("docs/archive-index.md")
    indexed_basenames = set(re.findall(r"([A-Za-z0-9_.-]+\.md)", archive_index))
    unacknowledged: list[str] = []
    for path in _prose_documents():
        rel = _rel(path)
        text = path.read_text(encoding="utf-8")
        lowered = text.lower()
        if any(marker in lowered for marker in _ACKNOWLEDGEMENT_MARKERS):
            # The document says out loud that some of what it cites is
            # untracked.
            continue
        for match in citation.finditer(text):
            target = match.group(1)
            if (REPO_ROOT / target).exists():
                continue
            base = target.rsplit("/", 1)[-1]
            if base in indexed_basenames:
                # Reachable through the tracked archive index.
                continue
            if text.count(base) > 1:
                # Named again outside the citation: the document is
                # talking about this file, not merely pointing at it.
                continue
            unacknowledged.append(f"{rel}: {target}")
    assert not unacknowledged, (
        "these documents cite a path that resolves nowhere -- not on disk, "
        "not in the archive index, and not acknowledged: "
        + "; ".join(unacknowledged[:12])
    )


# ---------------------------------------------------------------------------
# REQ-DOCDRIFT-012 -- the generated indexes are machine-independent
# ---------------------------------------------------------------------------


def test_the_generated_indexes_reference_only_tracked_documents() -> None:
    """The indexes may not link a document git does not track.

    The generator walks the filesystem, so a document that is untracked
    locally appears in the rendered index and then vanishes in a clean
    clone -- the tracked artifact becomes machine-dependent.
    """
    # req: REQ-DOCDRIFT-012
    for index_name in ("PLAN_INDEX.md", "EXECUTION_INDEX.md"):
        text = _read(f"docs/plans/{index_name}")
        linked = set(re.findall(r"`(docs/[A-Za-z0-9_./-]+\.md)`", text))
        for target in sorted(linked):
            if not (REPO_ROOT / target).exists():
                continue
            assert _tracked(target), (
                f"docs/plans/{index_name} links {target}, which git does not "
                "track; a clean clone would render a different index"
            )


# ---------------------------------------------------------------------------
# REQ-DOCDRIFT-013 -- no live plan carries retired Bifrost work
# ---------------------------------------------------------------------------


def test_no_open_plan_carries_retired_bifrost_work() -> None:
    """The gateway was retired on 2026-11-27; no open plan may build for it.

    Naming the gateway is not the defect -- the record of why it was
    retired is worth keeping, and a plan that still has to *delete* the
    gateway's residue has to name it. The defect is a **live
    instruction**: an open task that names the gateway without retiring
    it, or a live instruction to set the environment surface the
    retirement removed.
    """
    # req: REQ-DOCDRIFT-013
    retirement_markers = (
        "delete",
        "removed",
        "removing",
        "remove",
        "drop",
        "dropped",
        "retire",
        "retired",
        "decommission",
        "eliminate",
        "out of",
        "go away",
        "no longer",
    )
    plans_dir = REPO_ROOT / "docs" / "plans"
    offenders: list[str] = []
    for plan in sorted(plans_dir.glob("*.md")):
        if plan.name in {"PLAN_INDEX.md", "EXECUTION_INDEX.md"}:
            continue
        if _rel(plan) in RECORDS:
            # The remediation plan *records* the finding.
            continue
        text = plan.read_text(encoding="utf-8")
        status = ""
        for line in text.split("---", 2)[1].splitlines():
            if line.startswith("status:"):
                status = line.split(":", 1)[1].strip()
                break
        if status not in {"active", "partial", "draft"}:
            continue
        inert = _inert_line_numbers(text)
        for number, line in enumerate(text.splitlines(), start=1):
            lowered = line.lower()
            if "bifrost" not in lowered:
                continue
            is_open_task = line.lstrip().startswith(("- [ ]", "* [ ]"))
            if is_open_task and not any(
                marker in lowered for marker in retirement_markers
            ):
                offenders.append(
                    f"{plan.name}:{number} open task: {line.strip()[:90]!r}"
                )
                continue
            if _RETIRED_ENV_ASSIGNMENT.search(line) and number not in inert:
                offenders.append(
                    f"{plan.name}:{number} sets the retired env: {line.strip()[:90]!r}"
                )
    assert not offenders, (
        "these open plans still build for the retired Bifrost gateway: "
        + "; ".join(offenders[:10])
    )
