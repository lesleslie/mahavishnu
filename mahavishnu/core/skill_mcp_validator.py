# mahavishnu/core/skill_mcp_validator.py
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import TYPE_CHECKING

import yaml

if TYPE_CHECKING:
    from pathlib import Path

# Canonical MCP tool registry: tool names must match exactly what the running MCP server exposes.
# Triple-underscore tools arise when FastMCP converts Python names from servers with hyphens.
#
# This is a hand-maintained snapshot, and it drifts in both directions: a name
# the fleet stopped serving stays here and vouches for a tool that does not
# exist, and a tool the fleet added stays missing and makes a live reference
# look stale. ``tests/unit/test_config_validator_mcp.py`` pins both halves
# against the checked-in surface snapshot, so a drift surfaces as a failing
# test rather than as a quietly wrong report.
#
# req: REQ-MCPTD-010 — the set names only tools a live server serves,
# under their current names.
KNOWN_TOOLS: frozenset[str] = frozenset(
    {
        # crackerjack (port 8676)
        "mcp__crackerjack__crackerjack_search_code",
        "mcp__crackerjack__crackerjack_get_comprehensive_status",
        "mcp__crackerjack__crackerjack_get_stage_status",
        "mcp__crackerjack__crackerjack_run_stage",
        "mcp__crackerjack__crackerjack_analyze_errors",
        # akosha (port 8682)
        "mcp__akosha__akosha_search_all_systems",
        "mcp__akosha__akosha_search_code_patterns",
        "mcp__akosha__akosha_find_function_usage",
        "mcp__akosha__akosha_find_path",
        "mcp__akosha__akosha_detect_anomalies",
        "mcp__akosha__akosha_correlate_systems",
        "mcp__akosha__akosha_analyze_trends",
        "mcp__akosha__akosha_store_memory",
        "mcp__akosha__akosha_query_knowledge_graph",
        "mcp__akosha__akosha_get_graph_statistics",
        "mcp__akosha__akosha_run_fitness_analysis",
        # session-buddy (port 8678)
        "mcp__session-buddy__session_buddy_checkpoint",
        "mcp__session-buddy__session_buddy_search_conversations",
        "mcp__session-buddy__session_buddy_store_reflection",
        "mcp__session-buddy__session_buddy_search_entities",
        "mcp__session-buddy__session_buddy_get_activity_summary",
        "mcp__session-buddy__session_buddy_code_call_chain",
        "mcp__session-buddy__session_buddy_code_impact_analysis",
        "mcp__session-buddy__session_buddy__code_ingest_file_impl",
        "mcp__session-buddy__session_buddy__code_ingest_directory_impl",
        "mcp__session-buddy__session_buddy__code_search_symbols_impl",
        "mcp__session-buddy__session_buddy__code_get_symbol_graph_impl",
        "mcp__session-buddy__session_buddy__code_list_projects_impl",
        # mahavishnu (port 8680)
        "mcp__mahavishnu__mahavishnu_pool_health",
        "mcp__mahavishnu__mahavishnu_trigger_workflow",
        "mcp__mahavishnu__get_health",
        "mcp__mahavishnu__mahavishnu_list_repos",
        "mcp__mahavishnu__mahavishnu_list_workflows",
        "mcp__mahavishnu__mahavishnu_get_workflow_status",
        "mcp__mahavishnu__mahavishnu_index_code_graph",
        "mcp__mahavishnu__mahavishnu_search_documentation",
        # oneiric (port 8681)
        "mcp__oneiric__oneiric_list_adapters",
        "mcp__oneiric__oneiric_get_adapter",
        "mcp__oneiric__oneiric_store_adapter",
        "mcp__oneiric__oneiric_read_context",
        "mcp__oneiric__oneiric_write_context",
        "mcp__oneiric__oneiric_read_progress",
        "mcp__oneiric__oneiric_write_progress",
        "mcp__oneiric__oneiric_read_settings",
        "mcp__oneiric__oneiric_write_settings",
        "mcp__oneiric__oneiric_schedule_task",
        # mahavishnu (port 8680) — durable state + service registry
        "mcp__mahavishnu__mahavishnu_kv_put",
        "mcp__mahavishnu__mahavishnu_kv_get",
        "mcp__mahavishnu__mahavishnu_upsert_service",
        "mcp__mahavishnu__mahavishnu_record_event",
        # context7 (plugin)
        "mcp__plugin_context7_context7__query-docs",
        "mcp__plugin_context7_context7__resolve-library-id",
        # akosha (port 8682) — additional live tools
        "mcp__akosha__get_liveness",
        "mcp__akosha__get_readiness",
        "mcp__akosha__akosha_get_system_metrics",
        "mcp__akosha__health_check_all",
        "mcp__akosha__wait_for_dependency",
        # session-buddy (port 8678) — additional live tools
        "mcp__session-buddy__session_buddy_quick_search",
        "mcp__session-buddy__session_buddy_search_by_concept",
        "mcp__session-buddy__session_buddy_search_temporal",
        "mcp__session-buddy__session_buddy_extract_and_store_memory_tool",
        "mcp__session-buddy__session_buddy_reflection_stats",
        "mcp__session-buddy__session_buddy_create_entity",
        "mcp__session-buddy__session_buddy_create_relation",
        "mcp__session-buddy__session_buddy_find_duplicates",
        "mcp__session-buddy__session_buddy_add_observation",
        "mcp__session-buddy__session_buddy_record_fix_success",
        "mcp__session-buddy__session_buddy_crackerjack_patterns",
        "mcp__session-buddy__session_buddy_query_similar_errors",
        "mcp__session-buddy__session_buddy_get_crackerjack_quality_metrics",
        "mcp__session-buddy__health_check_all",
        "mcp__session-buddy__get_liveness",
        "mcp__session-buddy__get_readiness",
        "mcp__session-buddy__session_buddy_start",
        "mcp__session-buddy__session_buddy_end",
        "mcp__session-buddy__session_buddy_status",
        # oneiric (port 8681) — additional live tools
        "mcp__oneiric__oneiric_get_adapter_health",
        "mcp__oneiric__oneiric_validate_adapter",
        "mcp__oneiric__oneiric_list_adapter_versions",
        "mcp__oneiric__oneiric_get_contract_info",
        # mahavishnu (port 8680) — additional live tools
        "mcp__mahavishnu__mahavishnu_list_services",
        "mcp__mahavishnu__mahavishnu_get_service",
        "mcp__mahavishnu__mahavishnu_list_events",
        # mahavishnu (port 8680) — additional live tools
        "mcp__mahavishnu__mahavishnu_pool_scale",
        "mcp__mahavishnu__mahavishnu_pool_close",
        "mcp__mahavishnu__mahavishnu_pool_close_all",
        "mcp__mahavishnu__mahavishnu_pool_monitor",
        "mcp__mahavishnu__mahavishnu_pool_search_memory",
        "mcp__mahavishnu__mahavishnu_pool_list",
        "mcp__mahavishnu__mahavishnu_get_workflow_statistics",
        "mcp__mahavishnu__mahavishnu_search_workflows",
        "mcp__mahavishnu__mahavishnu_cancel_workflow",
        "mcp__mahavishnu__mahavishnu_heal_workflows",
        "mcp__mahavishnu__mahavishnu_get_observability_metrics",
        "mcp__mahavishnu__health_check_all",
        "mcp__mahavishnu__get_liveness",
        "mcp__mahavishnu__get_readiness",
        # crackerjack (port 8676) — additional live tools
        "mcp__crackerjack__crackerjack_list_skills",
        "mcp__crackerjack__health_check_all",
        "mcp__crackerjack__get_liveness",
        "mcp__crackerjack__get_readiness",
        # mahavishnu (port 8680) — named by the agent and skill estate
        "mcp__mahavishnu__discover_tools",
        "mcp__mahavishnu__mahavishnu_execute_capability",
        "mcp__mahavishnu__mahavishnu_get_bodai_status",
        "mcp__mahavishnu__mahavishnu_kv_list",
        "mcp__mahavishnu__mahavishnu_mcp_get_metrics",
        "mcp__mahavishnu__mahavishnu_plan_list",
        "mcp__mahavishnu__mahavishnu_pool_route_execute",
        "mcp__mahavishnu__mahavishnu_pool_spawn",
        # mahavishnu jot store (port 8680)
        "mcp__mahavishnu__mahavishnu_jot_add",
        "mcp__mahavishnu__mahavishnu_jot_defer",
        "mcp__mahavishnu__mahavishnu_jot_delete",
        "mcp__mahavishnu__mahavishnu_jot_dispatch",
        "mcp__mahavishnu__mahavishnu_jot_done",
        "mcp__mahavishnu__mahavishnu_jot_drain",
        "mcp__mahavishnu__mahavishnu_jot_edit",
        "mcp__mahavishnu__mahavishnu_jot_export_markdown",
        "mcp__mahavishnu__mahavishnu_jot_list",
        "mcp__mahavishnu__mahavishnu_jot_reopen",
        "mcp__mahavishnu__mahavishnu_jot_resurface",
        "mcp__mahavishnu__mahavishnu_jot_retry",
        "mcp__mahavishnu__mahavishnu_jot_search",
        "mcp__mahavishnu__mahavishnu_jot_show",
        "mcp__mahavishnu__mahavishnu_jot_vitals",
        # session-buddy (port 8678) — task list
        "mcp__session-buddy__session_buddy_tasks_create",
        "mcp__session-buddy__session_buddy_tasks_update",
        "mcp__session-buddy__session_buddy_tasks_complete",
    }
)

# Canonical port map: server name (as it appears in skill docs) -> correct port
KNOWN_PORTS: dict[str, int] = {
    "crackerjack": 8676,
    "session-buddy": 8678,
    "session_buddy": 8678,
    "mahavishnu": 8680,
    "oneiric": 8681,
    "akosha": 8682,
}

_MCP_REF_RE = re.compile(
    r"mcp__[a-zA-Z\d](?:[a-zA-Z\d-]*[a-zA-Z\d])?___?[\w]+(?:__[\w]+)*"
)
_PORT_RE = re.compile(
    r"\b(crackerjack|session[_-]buddy|mahavishnu|oneiric|akosha)\b[^.\n]*?\bport\s+(\d{4,5})",
    re.IGNORECASE,
)


@dataclass
class AgentValidationReport:
    path: Path
    stale_refs: list[str] = field(default_factory=list)
    description_too_long: bool = False
    has_ecosystem_refs: bool = False


@dataclass
class SkillValidationReport:
    path: Path
    stale_refs: list[str] = field(default_factory=list)
    has_mcp_section: bool = False
    wrong_ports: list[str] = field(default_factory=list)


def extract_mcp_refs(content: str) -> list[str]:
    """Return all mcp__<server>__<tool> patterns found in content."""
    return _MCP_REF_RE.findall(content)


def validate_agent_file(path: Path) -> AgentValidationReport:
    """Validate a single agent .md file."""
    report = AgentValidationReport(path=path)
    content = path.read_text()

    if content.startswith("---"):
        parts = content.split("---", 2)
        if len(parts) >= 3:
            try:
                frontmatter = yaml.safe_load(parts[1]) or {}
            except yaml.YAMLError:
                frontmatter = {}
            description = str(frontmatter.get("description", ""))
            if len(description) > 300:
                report.description_too_long = True

    refs = extract_mcp_refs(content)
    report.has_ecosystem_refs = bool(refs)
    report.stale_refs = [r for r in refs if r not in KNOWN_TOOLS]
    return report


def validate_skill_file(path: Path) -> SkillValidationReport:
    """Validate a single skill SKILL.md file."""
    report = SkillValidationReport(path=path)
    content = path.read_text()

    report.has_mcp_section = "## Available MCP Servers" in content

    refs = extract_mcp_refs(content)
    report.stale_refs = [r for r in refs if r not in KNOWN_TOOLS]

    for match in _PORT_RE.finditer(content):
        server_raw, port_str = match.group(1), match.group(2)
        server = server_raw.lower().replace("-", "_").replace(" ", "_")
        canonical_key = server_raw.lower()
        correct_port = KNOWN_PORTS.get(canonical_key) or KNOWN_PORTS.get(server)
        if correct_port and int(port_str) != correct_port:
            report.wrong_ports.append(
                f"{server_raw}: found port {port_str}, expected {correct_port}"
            )

    return report


def validate_agent_dir(directory: Path) -> dict[str, AgentValidationReport]:
    """Validate all *.md files in an agents directory."""
    return {
        path.name: validate_agent_file(path) for path in sorted(directory.glob("*.md"))
    }


def validate_skill_dir(
    directory: Path, *, skip_archive: bool = True
) -> dict[str, SkillValidationReport]:
    """Validate all SKILL.md files recursively under a skills directory.

    skip_archive: when True (default), ignores files under any .archive/ subdirectory.
    """
    return {
        str(path.relative_to(directory)): validate_skill_file(path)
        for path in sorted(directory.rglob("SKILL.md"))
        if not (skip_archive and ".archive" in path.parts)
    }


__all__ = [
    "KNOWN_PORTS",
    "KNOWN_TOOLS",
    "AgentValidationReport",
    "SkillValidationReport",
    "extract_mcp_refs",
    "validate_agent_dir",
    "validate_agent_file",
    "validate_skill_dir",
    "validate_skill_file",
]
