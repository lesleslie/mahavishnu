#!/usr/bin/env python3
"""audit_mcp_tool_e2e.py — check that every registered MCP tool has an e2e test.

The enforcement point for §4 of
``docs/decisions/mcp-backend-wiring-discipline.md``:

    "For every MCP tool registration, a corresponding integration test at
    ``tests/integration/test_<tool>_e2e.py`` MUST exist and assert non-empty
    results within the smoke-test window. CI fails if a tool is registered
    without an integration test. This is a wire-up lint rule — not a 'make
    it nicer' guideline."

§4 says *CI fails*. This repository has no CI — ``.github/workflows/`` does
not exist — so §4 was prose with nothing behind it, and the 2026-11-29
Execution Index audit recorded the consequence: 175 of the 180 registered
tools had no e2e test, and the one rule that was supposed to catch that
was never consulted by anything.

A hard gate cannot close that gap. 175 pre-existing gaps would block every
merge, so the gate would be switched off and the rule would stay
unenforced. So this script follows the pattern the repository already uses
for every other drift rule — **baseline, then tighten**:

- ``--baseline PATH`` names the recorded gaps. A gap already recorded does
  not fail the run; a **new** gap does. Pre-existing debt stays visible
  without blocking, and the baseline is ratcheted down as the debt is paid.
- ``--write-baseline PATH`` records the current gaps, so the ratchet is an
  explicit, reviewable act rather than a side effect of running the audit.

That is the same contract the doc-drift gate (``scripts/audit_doc_drift.py
--baseline``), the orphan gate (``scripts/audit_orphans.py --baseline``)
and the citation gate (``scripts/audit_plan_citations.py --baseline``)
use, and the shape of ``--baseline`` / ``--write-baseline`` follows
``scripts/audit_plan_citations.py`` exactly.

**What counts as covered.** A tool is covered when this repository holds
``tests/integration/test_<tool>_e2e.py`` — or the same file named after the
tool's bare name, without the ``mahavishnu_`` component prefix, which is
how the existing tests are named (``mahavishnu_pool_spawn`` is covered by
``test_pool_spawn_e2e.py``) — *and* that file makes at least one real
assertion. "Real" means an ``assert`` statement whose condition is not the
literal ``True``; a file of ``assert True`` markers proves nothing.

The assertion check is a **shape** check, not a semantic one: it proves the
file asserts *something*, not that the assertion is a non-emptiness check.
Whether a given assertion really is a non-emptiness check is a human
judgement, and the baseline is where that judgement is recorded.

**Scope.** The tools audited are the ones *this* repository registers:
the ``TOOL_VERSIONS`` registry in ``mahavishnu/mcp/tool_versions.py``,
which holds exactly the names the mahavishnu MCP server serves. The rule
in §4 is fleet-wide, but the e2e convention (``tests/integration/
test_<tool>_e2e.py``) names files in *this* repository's test tree, so a
sibling repository's tool cannot be covered by a file here. Widening the
audit to the whole fleet is the monthly sweep of §5, not this script.

Usage::

    python scripts/audit_mcp_tool_e2e.py
    python scripts/audit_mcp_tool_e2e.py --json
    python scripts/audit_mcp_tool_e2e.py --baseline docs/audit-inventory/mcp-tool-e2e-baseline.json
    python scripts/audit_mcp_tool_e2e.py --write-baseline <path>

Exit codes: 0 = no new gaps, 1 = new gaps, 2 = misconfigured.

This is a CLI entry point, so ``print()`` is allowed here and nowhere else
in the package.
"""

from __future__ import annotations

import argparse
import ast
import json
from dataclasses import dataclass
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

#: The recorded gaps. A gap in this file does not fail the run.
DEFAULT_BASELINE: Path = (
    REPO_ROOT / "docs" / "audit-inventory" / "mcp-tool-e2e-baseline.json"
)

#: Where this repository's e2e tests live.
INTEGRATION_DIR: Path = Path("tests") / "integration"

#: The component prefix every tool this server registers carries. The
#: repository's own tests are named after the *bare* tool name, so both
#: spellings are accepted as a candidate file name.
COMPONENT_PREFIX: str = "mahavishnu_"

#: The gap categories. A tool is in one of them, or in none of them.
CATEGORY_MISSING: str = "missing_e2e_test"
CATEGORY_NO_ASSERT: str = "e2e_test_without_assertion"
CATEGORY_UNPARSABLE: str = "e2e_test_unparsable"


@dataclass(frozen=True)
class Gap:
    """One registered tool that §4 would have rejected."""

    tool: str
    category: str
    detail: str

    def key(self) -> str:
        """Stable identity for baseline matching.

        The category is part of the key because a tool that gains a test
        file which asserts nothing has not become covered — it has moved
        from one gap to another, and the move is still a gap.
        """
        return f"{self.category}|{self.tool}"


def registered_tools() -> list[str]:
    """The names this repository's MCP server registers.

    Read from the ``TOOL_VERSIONS`` registry rather than from a live
    ``tools/list``: the registry is the repository's own record of the
    served surface, it needs no server running, and it cannot change
    under the audit's feet.
    """
    from mahavishnu.mcp.tool_versions import TOOL_VERSIONS

    return sorted(TOOL_VERSIONS)


def candidate_stems(tool: str) -> tuple[str, ...]:
    """The file-name stems that would cover ``tool``, most specific first.

    ``mahavishnu_pool_spawn`` is covered by either
    ``test_mahavishnu_pool_spawn_e2e.py`` (the §4 convention spelled in
    full) or ``test_pool_spawn_e2e.py`` (how this repository's existing
    tests are actually named).
    """
    stems = [tool]
    if tool.startswith(COMPONENT_PREFIX):
        stems.append(tool[len(COMPONENT_PREFIX) :])
    return tuple(stems)


def _assertions_in(path: Path) -> tuple[int, str | None]:
    """Count the file's real assertions, and report why it could not be read.

    Returns ``(count, problem)``. ``problem`` is ``None`` when the file
    parsed; otherwise it says what went wrong, so the finding can say
    why the file does not count as coverage.
    """
    try:
        source = path.read_text(encoding="utf-8")
    except OSError as error:
        return (0, f"the file could not be read ({error!r})")
    try:
        tree = ast.parse(source)
    except SyntaxError as error:
        return (0, f"the file does not parse ({error.msg} at line {error.lineno})")

    count = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assert):
            continue
        # ``assert True`` is a marker, not a check.
        if isinstance(node.test, ast.Constant) and node.test.value is True:
            continue
        count += 1
    return (count, None)


def _coverage_file(integration_dir: Path, tool: str) -> Path | None:
    """The e2e file that would cover ``tool``, when one exists."""
    for stem in candidate_stems(tool):
        candidate = integration_dir / f"test_{stem}_e2e.py"
        if candidate.is_file():
            return candidate
    return None


def find_gaps(root: Path, tools: list[str]) -> list[Gap]:
    """The tools that §4 would reject, in a stable order."""
    integration_dir = root / INTEGRATION_DIR
    gaps: list[Gap] = []
    for tool in tools:
        coverage = _coverage_file(integration_dir, tool)
        if coverage is None:
            stems = ", ".join(candidate_stems(tool))
            gaps.append(
                Gap(
                    tool=tool,
                    category=CATEGORY_MISSING,
                    detail=(
                        "no "
                        + " or ".join(
                            f"{INTEGRATION_DIR.as_posix()}/test_{stem}_e2e.py"
                            for stem in candidate_stems(tool)
                        )
                        + f" (accepted stems: {stems})"
                    ),
                )
            )
            continue

        count, problem = _assertions_in(coverage)
        if problem is not None:
            gaps.append(
                Gap(
                    tool=tool,
                    category=CATEGORY_UNPARSABLE,
                    detail=f"{coverage.name}: {problem}",
                )
            )
            continue
        if count == 0:
            gaps.append(
                Gap(
                    tool=tool,
                    category=CATEGORY_NO_ASSERT,
                    detail=(
                        f"{coverage.name} makes no assertion other than 'assert True'"
                    ),
                )
            )
    return gaps


def load_baseline(path: Path) -> set[str]:
    """Read a baseline file into a set of gap keys.

    A missing or unreadable baseline yields an empty set, so a typo in
    the path fails loudly (every gap is new) instead of silently
    passing.
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return set()
    keys: set[str] = set()
    if not isinstance(payload, dict):
        return keys
    for entry in payload.get("gaps", []):
        if isinstance(entry, dict):
            category = str(entry.get("category", ""))
            tool = str(entry.get("tool", ""))
            if category and tool:
                keys.add(f"{category}|{tool}")
    return keys


def render_json(gaps: list[Gap], tools: list[str]) -> str:
    """Render the findings as a JSON document."""
    return json.dumps(
        {
            "tools_registered": len(tools),
            "gaps": [
                {
                    "category": gap.category,
                    "detail": gap.detail,
                    "tool": gap.tool,
                }
                for gap in gaps
            ],
        },
        indent=2,
        sort_keys=True,
    )


def render_baseline(gaps: list[Gap], tools: list[str]) -> str:
    """Render the findings as a baseline document."""
    return json.dumps(
        {
            "schema": "mcp-tool-e2e-baseline/v1",
            "tools_registered": len(tools),
            "gaps": [
                {
                    "category": gap.category,
                    "detail": gap.detail,
                    "tool": gap.tool,
                }
                for gap in gaps
            ],
        },
        indent=2,
        sort_keys=True,
    )


def render_markdown(gaps: list[Gap], tools: list[str]) -> str:
    """Render the findings as a Markdown report."""
    lines = [
        "# MCP tool e2e audit",
        "",
        f"{len(tools)} registered tool(s), {len(gaps)} gap(s).",
        "",
    ]
    if not gaps:
        lines.append("Every registered tool has an e2e test.")
        return "\n".join(lines)
    lines.append("| Tool | Category | Detail |")
    lines.append("|---|---|---|")
    for gap in gaps:
        lines.append(f"| `{gap.tool}` | {gap.category} | {gap.detail} |")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """The audit's command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="the repository to audit (default: this repository)",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=DEFAULT_BASELINE,
        help=(
            "baseline file of known gaps; matching gaps do not fail the "
            "audit (default: docs/audit-inventory/mcp-tool-e2e-baseline.json)"
        ),
    )
    parser.add_argument(
        "--write-baseline",
        type=Path,
        help="Write the current gaps to this baseline file and exit.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON.")
    parser.add_argument("--out", type=Path, help="Write the report to this path.")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the audit and return a shell exit code."""
    args = build_parser().parse_args(argv)

    root: Path = args.repo_root.resolve()
    if not root.is_dir():
        print(f"error: root directory not found: {root}", file=sys.stderr)
        return 2

    tools = registered_tools()
    if not tools:
        print("error: the tool registry is empty -- nothing to audit", file=sys.stderr)
        return 2

    gaps = find_gaps(root, tools)

    if args.write_baseline is not None:
        args.write_baseline.parent.mkdir(parents=True, exist_ok=True)
        args.write_baseline.write_text(render_baseline(gaps, tools), encoding="utf-8")
        print(f"wrote {len(gaps)} gap(s) to {args.write_baseline}")
        return 0

    baseline = load_baseline(args.baseline)
    new_gaps = [gap for gap in gaps if gap.key() not in baseline]
    covered = len(tools) - len(gaps)

    body = (
        render_json(new_gaps, tools) if args.json else render_markdown(new_gaps, tools)
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(body, encoding="utf-8")
    elif args.json:
        print(body)

    summary = (
        f"mcp tool e2e: {len(tools)} registered, {covered} covered, "
        f"{len(gaps)} gap(s), {len(new_gaps)} new"
    )
    if new_gaps:
        print(f"{summary} -- FAIL", file=sys.stderr)
        for gap in new_gaps:
            print(f"  {gap.category}: {gap.tool}", file=sys.stderr)
        print(
            "  the gap is new: add the tool's e2e test, or record it in "
            f"{args.baseline}",
            file=sys.stderr,
        )
        return 1
    print(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
