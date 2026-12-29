"""Canonical ecosystem status MCP tools (Control Plane Phase 3).

These tools expose the unified :class:`EcosystemStatusReport` so that
agents can query a single canonical source of truth for ecosystem health,
capabilities, and routing readiness.

See: ``mahavishnu/core/mahavishnu_ecosystem_status.py`` for the report models and
     ``EcosystemStatusService`` for the collection logic.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from mahavishnu.core.ecosystem_status import DEFAULT_SECTION_TIMEOUT_MS

if TYPE_CHECKING:
    from mcp_common.fastmcp import FastMCP

logger = logging.getLogger(__name__)

#: Report sections selectable via the ``sections`` parameter. Envelope
#: metadata (``schema_version``, ``status``, ``generated_at``,
#: ``duration_ms``, ``request_id``) is always present and is not a section.
_SECTION_NAMES: tuple[str, ...] = (
    "services",
    "adapters",
    "workflows",
    "recovery",
    "alerts",
    "capabilities",
    "recommendations",
    "errors",
)


def register_ecosystem_tools(mcp: FastMCP) -> None:
    """Register canonical ecosystem status tools.

    Args:
        mcp: FastMCP server instance.
    """

    @mcp.tool()
    async def mahavishnu_ecosystem_status(
        sections: list[str] | None = None,
        timeout_per_section_ms: int = DEFAULT_SECTION_TIMEOUT_MS,
    ) -> dict[str, Any]:
        """Get canonical ecosystem health status across all services and adapters.

        Returns a unified status report with schema_version, overall status,
        per-section data (services, adapters, workflows, recovery, alerts,
        capabilities), and optional operational recommendations.
        ``services`` is ordered as configured and is accompanied by
        ``configured_services`` (the resolved configured order).

        Args:
            sections: Optional list of sections to include
                      (services, adapters, workflows, recovery, alerts,
                      capabilities, recommendations, errors). None = all.
                      Asking only for ``services`` and/or ``errors`` takes a
                      focused path that probes the fleet without collecting
                      the unrelated sections. An unrecognized name is never
                      dropped silently: it is reported under
                      ``invalid_sections`` alongside the canonical
                      ``available_sections`` list, so the caller can correct
                      itself.
            timeout_per_section_ms: Per-section collection timeout in
                                    milliseconds. A section that overruns
                                    becomes an error entry rather than a
                                    hang. The default (15 s) exceeds the
                                    slowest configured probe (5 s), so the
                                    services map is still returned whole.
                                    A caller that passes a smaller budget
                                    gets a smaller one: each probe is
                                    then capped at the budget less a
                                    margin, and the configured per-endpoint
                                    ``timeout_s`` is honoured only when
                                    the budget allows it. A component
                                    that does not fit the budget is
                                    reported as a timeout -- with an
                                    error that says the budget ran out,
                                    not that the component was slow.
        """
        from mahavishnu.core.context import get_app_from_context
        from mahavishnu.core.ecosystem_status import (
            EcosystemStatusService,
            build_service_configs,
        )

        app = get_app_from_context()
        service = EcosystemStatusService(
            section_timeout_ms=timeout_per_section_ms,
            service_configs=build_service_configs(),
            recovery_provider=app
            if app and hasattr(app, "get_recovery_summary")
            else None,
        )
        if sections and set(sections) <= {"services", "errors"}:
            # Focused fleet read: a slow unrelated section must not starve it.
            report = await service.generate_services_report()
        else:
            report = await service.generate_report()
        data = report.model_dump(mode="json")

        if sections:
            filtered: dict[str, Any] = {
                "schema_version": data["schema_version"],
                "status": data["status"],
                "generated_at": data["generated_at"],
                "duration_ms": data["duration_ms"],
            }
            if "services" in sections:
                filtered["configured_services"] = data.get("configured_services", [])
            invalid: list[str] = []
            for s in sections:
                if s in _SECTION_NAMES and s in data:
                    filtered[s] = data[s]
                elif s not in invalid:
                    invalid.append(s)
            if invalid:
                # A caller that asked for a section that does not exist
                # would otherwise receive a well-formed but empty report
                # and read it as "everything is fine". Surface the bad
                # names and the canonical list instead. The overall health
                # verdict in ``status`` is deliberately left untouched.
                filtered["invalid_sections"] = invalid
                filtered["available_sections"] = list(_SECTION_NAMES)
            return filtered

        return data

    @mcp.tool()
    async def mahavishnu_ecosystem_capabilities(
        capability: str | None = None,
    ) -> dict[str, Any]:
        """Query ecosystem capabilities by name or list all.

        Args:
            capability: Optional capability name filter (partial match,
                        case-insensitive).
        """
        from mahavishnu.core.context import get_app_from_context
        from mahavishnu.core.ecosystem_status import (
            EcosystemStatusService,
            build_service_configs,
        )

        app = get_app_from_context()
        service = EcosystemStatusService(
            service_configs=build_service_configs(),
            recovery_provider=app
            if app and hasattr(app, "get_recovery_summary")
            else None,
        )
        report = await service.generate_report()
        caps = report.capabilities

        if capability:
            caps = {k: v for k, v in caps.items() if capability.lower() in k.lower()}

        return {k: v.model_dump(mode="json") for k, v in caps.items()}

    @mcp.tool()
    async def mahavishnu_ecosystem_routing_readiness(
        task_class: str,
    ) -> dict[str, Any]:
        """Check routing readiness for a given task class.

        Returns which adapters are healthy enough to accept work for the
        specified task class, along with degradation trends and preference
        scores.

        Args:
            task_class: The task class to check routing readiness for
                        (e.g. AI_TASK, CODE_GENERATION).
        """
        from mahavishnu.core.context import get_app_from_context
        from mahavishnu.core.ecosystem_status import (
            EcosystemStatusService,
            build_service_configs,
        )

        app = get_app_from_context()
        service = EcosystemStatusService(
            service_configs=build_service_configs(),
            recovery_provider=app
            if app and hasattr(app, "get_recovery_summary")
            else None,
        )
        report = await service.generate_report()

        available_adapters = {}
        for name, adapter in report.adapters.items():
            available_adapters[name] = {
                "status": adapter.status.value,
                "capabilities": adapter.capabilities,
                "degradation_trend": (
                    adapter.degradation_trend.value
                    if adapter.degradation_trend
                    else None
                ),
                "preference_score": adapter.preference_score,
            }

        healthy = [n for n, a in available_adapters.items() if a["status"] == "ok"]
        degraded = [
            n for n, a in available_adapters.items() if a["status"] == "degraded"
        ]

        return {
            "task_class": task_class,
            "overall_status": report.status.value,
            "available_adapters": available_adapters,
            "healthy_count": len(healthy),
            "degraded_count": len(degraded),
            "recommendation": (
                f"Use {healthy[0]}"
                if healthy
                else f"No healthy adapters for {task_class}"
            ),
        }


__all__ = ["register_ecosystem_tools"]
