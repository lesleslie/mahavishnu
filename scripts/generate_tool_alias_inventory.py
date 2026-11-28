#!/usr/bin/env python3
"""Generate the Bodai fleet's tool-alias inventory.

# Implements: REQ-MCPTD-008

The first version of this inventory was generated once (2026-07-29) and
never refreshed, so it described a fleet that no longer exists: 73 slash
commands where there are now zero, a 345-tool universe where the fleet
serves 516, and an "orphan tool" metric that was a false positive from
the start.

This script makes the document regenerable, and — more importantly — makes
the drift it was written to detect detectable: every ``mcp__<server>__<tool>``
reference in the fleet's markdown estate is checked against the tool surface
the named server actually serves.

Two rules shape the output:

* **A tool nobody mentions is not an orphan.** MCP tools are called over the
  protocol, not through markdown. A tool with no markdown reference is
  simply undocumented in the estate; it is reported as information, never
  as a defect.
* **A reference to a tool that does not exist is a defect.** That is the
  thing this document exists to find.

Usage::

    python scripts/generate_tool_alias_inventory.py --output PATH
    python scripts/generate_tool_alias_inventory.py --output PATH --check
    python scripts/generate_tool_alias_inventory.py --live
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone, UTC
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_mcp_tool_surface import (
    DEFAULT_FIXTURE,
    SERVER_URLS,
    Surface,
    load_fixture,
    probe_live,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

#: The MCP reference pattern used across the fleet's markdown estate.
REFERENCE_PATTERN = re.compile(r"mcp__([a-z0-9_-]+)__([a-zA-Z0-9_]+)")

#: The markdown subtrees that carry tool references, per component.
CORPUS_DIRS = ("commands", "skills", "agents", "workflows")

#: The component prefixes the registered tool names carry. See
#: ``docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md``.
COMPONENT_PREFIXES = {
    "mahavishnu": "mahavishnu_",
    "akosha": "akosha_",
    "crackerjack": "crackerjack_",
    "session-buddy": "session_buddy_",
    "oneiric": "oneiric_",
}

#: The repositories whose markdown estate is scanned.
FLEET_ROOT = REPO_ROOT.parent


@dataclass(frozen=True)
class Reference:
    """One ``mcp__<server>__<tool>`` mention in the markdown estate."""

    server: str
    tool: str
    path: str
    line: int


@dataclass
class Scan:
    """Everything the scan found."""

    references: list[Reference] = field(default_factory=list)
    files: set[str] = field(default_factory=set)
    per_component: dict[str, int] = field(default_factory=dict)


def scan_markdown(fleet_root: Path) -> Scan:
    """Find every MCP tool reference in the fleet's markdown estate.

    The estate is the ``.claude/{commands,skills,agents,workflows}`` tree of
    each component. Only mahavishnu carries one today; the others are
    scanned anyway so the inventory keeps working if they grow one.
    """
    scan = Scan()
    if not fleet_root.is_dir():
        raise FileNotFoundError(f"fleet root does not exist: {fleet_root}")
    for component_dir in sorted(p for p in fleet_root.iterdir() if p.is_dir()):
        claude_dir = component_dir / ".claude"
        if not claude_dir.is_dir():
            continue
        for subdir in CORPUS_DIRS:
            base = claude_dir / subdir
            if not base.is_dir():
                continue
            for path in sorted(base.rglob("*.md")):
                if not path.is_file():
                    continue
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                relative = path.relative_to(fleet_root)
                scan.files.add(str(relative))
                for number, line in enumerate(text.splitlines(), start=1):
                    for match in REFERENCE_PATTERN.finditer(line):
                        scan.references.append(
                            Reference(
                                server=match.group(1),
                                tool=match.group(2),
                                path=str(relative),
                                line=number,
                            )
                        )
    for reference in scan.references:
        scan.per_component[reference.server] = (
            scan.per_component.get(reference.server, 0) + 1
        )
    return scan


def served_names(surface: Surface, server: str) -> set[str]:
    """The tool names one server serves."""
    return {record.name for record in surface.tools.get(server, [])}


def resolves(reference: Reference, surface: Surface) -> bool:
    """Is the referenced tool served by the named server?

    A reference names a *namespace* (``mcp__mahavishnu__``) while the
    registered name carries the *component prefix*
    (``mahavishnu_pool_route_execute``). Both forms are accepted, which
    also covers the mcp-common names the fleet shares and that carry no
    prefix at all.
    """
    names = served_names(surface, reference.server)
    if not names:
        return False
    if reference.tool in names:
        return True
    prefix = COMPONENT_PREFIXES.get(reference.server, "")
    return f"{prefix}{reference.tool}" in names


def discover_tools_contracts(surface: Surface) -> dict[str, str]:
    """Describe each server's ``discover_tools`` contract.

    Two shapes are in service across the fleet and a caller that assumes
    one breaks on the other:

    * **envelope** — a dict with ``loaded_tools``/``not_loaded_tools``.
      mahavishnu's own registration adds ``routable_workers`` when
      ``capability="ready"``.
    * **list** — a list of ``{name, description, inputSchema}`` entries,
      registered by mcp-common's profile dispatch.
    """
    contracts: dict[str, str] = {}
    for server in sorted(surface.tools):
        records = [
            record
            for record in surface.tools[server]
            if record.name == "discover_tools"
        ]
        if not records:
            contracts[server] = "not served"
            continue
        signature = records[0].signature
        params = re.findall(r"[a-zA-Z_][a-zA-Z0-9_]*", signature)
        if "capability" in params:
            contracts[server] = "envelope (query, capability)"
        else:
            contracts[server] = "list (query)"
    return contracts


def render(
    surface: Surface,
    scan: Scan,
    source_label: str,
    generated_on: str,
) -> str:
    """Render the inventory document."""
    broken: dict[tuple[str, str], list[Reference]] = {}
    referenced: set[tuple[str, str]] = set()
    for reference in scan.references:
        referenced.add((reference.server, reference.tool))
        if not resolves(reference, surface):
            broken.setdefault((reference.server, reference.tool), []).append(reference)

    contracts = discover_tools_contracts(surface)
    servers = sorted(surface.tools)

    lines: list[str] = []
    lines.append("---")
    lines.append(f"generated: {generated_on}")
    lines.append("generator: mahavishnu/scripts/generate_tool_alias_inventory.py")
    lines.append(f"surface_source: {source_label}")
    lines.append(f"components_scanned: {len(servers)}")
    for server in servers:
        lines.append(f"  - {server}")
    lines.append(f"markdown_files_scanned: {len(scan.files)}")
    lines.append(f"tool_references_scanned: {len(scan.references)}")
    lines.append(f"distinct_tools_referenced: {len(referenced)}")
    lines.append(f"broken_references: {len(broken)}")
    lines.append("---")
    lines.append("")
    lines.append("# Tool-Alias Inventory: Markdown References → MCP Tools")
    lines.append("")
    lines.append(
        "Which MCP tools the fleet's markdown estate names, and which of "
        "those names do not exist."
    )
    lines.append("")
    lines.append(
        "**Regenerate with** "
        "`python scripts/generate_tool_alias_inventory.py --output "
        "<path>`. Do not hand-edit: this document is a function of the "
        "fleet's tool surfaces and its markdown estate."
    )
    lines.append("")
    lines.append("## How to read this")
    lines.append("")
    lines.append(
        "- **A broken reference is a defect.** The document names a tool the "
        "server does not serve, so the call fails at run time."
    )
    lines.append(
        "- **A tool with no markdown reference is not an orphan.** MCP tools "
        "are called over the protocol, not through markdown. The count is "
        "reported as information, never as a finding."
    )
    lines.append(
        "- **The surface is read from the fleet's checked-in `tools/list` "
        "snapshot** (`tests/fixtures/mcp_surface/tools_list.json`), which "
        "`scripts/check_mcp_tool_surface.py --fixture` keeps current in "
        "CI. Pass `--live` to probe the running servers instead."
    )
    lines.append("")
    lines.append("## Tool surface per component")
    lines.append("")
    lines.append("| Component | Tools served | `discover_tools` |")
    lines.append("|---|---:|---|")
    for server in servers:
        lines.append(
            f"| {server} | {len(served_names(surface, server))} | "
            f"{contracts.get(server, 'unknown')} |"
        )
    lines.append("")
    if surface.unreachable:
        lines.append(
            "Servers not reachable in live mode: "
            + ", ".join(f"`{name}`" for name in surface.unreachable)
            + "."
        )
        lines.append("")
    lines.append("### The `discover_tools` divergence")
    lines.append("")
    lines.append(
        "The fleet does not have one contract for `discover_tools`. Two "
        "shapes are in service, and a caller that assumes one breaks on the "
        "other:"
    )
    lines.append("")
    lines.append(
        "- **Envelope** — a dict with `loaded_tools`, `not_loaded_tools`, "
        "`total_known` and a `hint`. Mahavishnu serves this, and adds "
        '`routable_workers` when `capability="ready"`.'
    )
    lines.append(
        "- **List** — a list of `{name, description, inputSchema}` entries. "
        "Akosha, crackerjack and session-buddy serve this through "
        "mcp-common's profile dispatch."
    )
    lines.append("")
    lines.append(
        "Oneiric serves no `discover_tools` at all. The decision record for "
        "converging these is in mahavishnu's "
        "`docs/decisions/2026-11-28-discover-tools-contract-divergence.md`."
    )
    lines.append("")
    lines.append("## Broken references")
    lines.append("")
    if broken:
        lines.append(f"**{len(broken)} reference(s) name a tool that does not exist.**")
        lines.append("")
        lines.append("| Reference | Occurrences | Where |")
        lines.append("|---|---:|---|")
        for (server, tool), refs in sorted(broken.items()):
            where = ", ".join(
                f"`{ref.path}:{ref.line}`"
                for ref in sorted(refs, key=lambda r: (r.path, r.line))
            )
            lines.append(f"| `mcp__{server}__{tool}` | {len(refs)} | {where} |")
    else:
        lines.append("None. Every tool named in the estate is served.")
    lines.append("")
    lines.append("## Tools with no markdown reference")
    lines.append("")
    lines.append(
        "Informational. These are served but never named in the markdown "
        "estate — the expected shape for an MCP-first fleet. *Referenced* "
        "counts the references that resolve; a broken reference appears "
        "in neither column."
    )
    lines.append("")
    lines.append("| Component | Served | Referenced | Unreferenced |")
    lines.append("|---|---:|---:|---:|")
    for server in servers:
        names = served_names(surface, server)
        named = sum(
            1
            for ref_server, ref_tool in referenced
            if ref_server == server
            and resolves(Reference(ref_server, ref_tool, "", 0), surface)
        )
        lines.append(f"| {server} | {len(names)} | {named} | {len(names) - named} |")
    lines.append("")
    lines.append("## Method")
    lines.append("")
    lines.append(
        "1. Read the fleet's tool surface — the checked-in `tools/list` "
        "snapshot, or the running servers with `--live`."
    )
    lines.append(
        "2. Walk each component's `.claude/{commands,skills,agents,workflows}"
        "/**/*.md` for `mcp__<server>__<tool>` mentions."
    )
    lines.append(
        "3. Resolve each mention against the named server's surface, "
        "accepting the bare name or the component-prefixed name."
    )
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(
        "_The 2026-07-29 version of this document reported 73 slash commands "
        "and 330 'orphan tools'. The slash commands were retired in the "
        "2026-11-28 consolidation, and the orphan count was a false "
        "positive: it measured tools absent from markdown, not tools absent "
        "from the fleet._"
    )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="the document to write; omit to print to stdout",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 1 when the document differs from the rendered output",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="probe the running servers instead of the checked-in snapshot",
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=DEFAULT_FIXTURE,
        help="the checked-in tools/list snapshot to analyse",
    )
    parser.add_argument(
        "--generated-on",
        default=None,
        help="the date stamp to write (defaults to today)",
    )
    args = parser.parse_args(argv)

    if args.live:
        surface = probe_live(SERVER_URLS)
        source_label = "live servers"
    else:
        surface = load_fixture(args.fixture)
        source_label = "checked-in tools/list snapshot"

    scan = scan_markdown(FLEET_ROOT)
    generated_on = (
        args.generated_on or datetime.now(tz=UTC).astimezone().date().isoformat()
    )
    document = render(surface, scan, source_label, generated_on)

    if args.output is None:
        print(document)
        return 0

    if args.check:
        if not args.output.exists():
            print(f"{args.output} does not exist", file=sys.stderr)
            return 1
        current = args.output.read_text(encoding="utf-8")
        if current != document:
            print(f"{args.output} is stale", file=sys.stderr)
            return 1
        print(f"{args.output} is current")
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(document, encoding="utf-8")
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
