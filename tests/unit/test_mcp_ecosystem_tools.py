"""Unit tests for mahavishnu.mcp.tools.ecosystem_tools.

The module exposes ``register_ecosystem_tools`` which attaches three
canonical-status FastMCP tools. All three tools lazily import
``get_app_from_context`` and ``EcosystemStatusService`` at call time, so
the tests monkeypatch those source modules with fakes that return
hand-crafted ``EcosystemStatusReport``-shaped data.

The public *contract* of the tools (their published input schema and
their Python signature) is pinned separately against a real FastMCP
server, because that is the surface an MCP client actually sees.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from mcp_common.fastmcp import FastMCP
import pytest

from mahavishnu.core.ecosystem_status import EcosystemStatusReport
import mahavishnu.mcp.tools.ecosystem_tools as et_module
from mahavishnu.mcp.tools.ecosystem_tools import register_ecosystem_tools

pytestmark = pytest.mark.unit


class _StubMCP:
    """Minimal FastMCP stand-in that returns decorated functions unchanged."""

    def __init__(self) -> None:
        self.tools: dict[str, object] = {}

    def tool(self):
        def decorator(fn):
            self.tools[fn.__name__] = fn
            return fn

        return decorator


def _adapter(
    name: str, status_value: str, *, has_trend: bool = True
) -> SimpleNamespace:
    return SimpleNamespace(
        status=SimpleNamespace(value=status_value),
        capabilities={"code_generation": "ok"},
        degradation_trend=SimpleNamespace(value="stable") if has_trend else None,
        preference_score=0.5,
        name=name,
    )


def _capability(name: str, status_value: str) -> SimpleNamespace:
    cap = SimpleNamespace(status=SimpleNamespace(value=status_value))
    cap.model_dump = MagicMock(return_value={"name": name, "status": status_value})
    return cap


def _make_report(
    *,
    overall: str = "ok",
    adapters: dict[str, SimpleNamespace] | None = None,
    capabilities: dict[str, SimpleNamespace] | None = None,
) -> MagicMock:
    """Build a mock EcosystemStatusReport with the shape the tools read."""
    report = MagicMock()
    report.status = SimpleNamespace(value=overall)
    report.capabilities = capabilities or {}
    report.adapters = adapters or {}
    report.model_dump = MagicMock(
        return_value={
            "schema_version": "1.0",
            "status": overall,
            "generated_at": "2026-01-01T00:00:00Z",
            "duration_ms": 12.0,
            "services": {"session_buddy": {"status": "ok"}},
            "configured_services": ["session_buddy"],
            "adapters": {
                n: {"status": a.status.value} for n, a in (adapters or {}).items()
            },
            "capabilities": {
                n: {"name": n, "status": c.status.value}
                for n, c in (capabilities or {}).items()
            },
            "workflows": {"active": 0},
            "recovery": {"mcp_available": False},
            "alerts": {"total": 0},
            "recommendations": [],
            "errors": [],
        }
    )
    return report


@pytest.fixture
def stub_mcp() -> _StubMCP:
    return _StubMCP()


@pytest.fixture
def fake_report() -> MagicMock:
    return _make_report(
        overall="ok",
        adapters={
            "prefect": _adapter("prefect", "ok"),
            "llamaindex": _adapter("llamaindex", "degraded"),
            "agno": _adapter("agno", "ok"),
        },
        capabilities={
            "code_generation": _capability("code_generation", "ok"),
            "code_review": _capability("code_review", "ok"),
            "vector_search": _capability("vector_search", "degraded"),
        },
    )


def _patch_service(
    monkeypatch: pytest.MonkeyPatch, report: MagicMock, app: object | None = None
) -> MagicMock:
    """Patch the lazy imports used inside the tool functions."""
    service_instance = MagicMock()
    service_instance.generate_report = AsyncMock(return_value=report)
    service_instance.generate_services_report = AsyncMock(return_value=report)
    service_cls = MagicMock(return_value=service_instance)
    monkeypatch.setattr("mahavishnu.core.context.get_app_from_context", lambda: app)
    monkeypatch.setattr(
        "mahavishnu.core.ecosystem_status.EcosystemStatusService", service_cls
    )
    return service_cls


def test_register_attaches_three_tools(stub_mcp: _StubMCP) -> None:
    register_ecosystem_tools(stub_mcp)
    assert set(stub_mcp.tools) == {
        "mahavishnu_ecosystem_status",
        "mahavishnu_ecosystem_capabilities",
        "mahavishnu_ecosystem_routing_readiness",
    }
    # Module export
    assert "register_ecosystem_tools" in et_module.__all__


async def test_ecosystem_status_contract_drops_include_details() -> None:
    """The published contract must not advertise the dead ``include_details``.

    ``include_details`` was declared on the tool but never read by the
    body — ``EcosystemStatusService.generate_report()`` has no matching
    option, so the flag was a no-op that lied to callers. It was removed
    rather than wired, so neither the MCP input schema nor the Python
    signature nor the docstring may carry it any more.
    """
    server = FastMCP("ecosystem-tools-schema-test")
    register_ecosystem_tools(server)

    tool = await server.get_tool("mahavishnu_ecosystem_status")

    # The wire contract: the schema every MCP client validates against.
    properties = tool.parameters.get("properties", {})
    assert "include_details" not in properties
    assert set(properties) == {"sections", "timeout_per_section_ms"}

    # The Python-level contract.
    signature_params = inspect.signature(tool.fn).parameters
    assert "include_details" not in signature_params
    assert set(signature_params) == {"sections", "timeout_per_section_ms"}

    # The advertised documentation.
    assert "include_details" not in (tool.fn.__doc__ or "")


async def test_ecosystem_status_returns_full_report(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    _patch_service(monkeypatch, fake_report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_status"]

    result = await fn()
    assert result["schema_version"] == "1.0"
    assert result["status"] == "ok"
    assert "services" in result
    assert "adapters" in result
    assert "capabilities" in result


async def test_ecosystem_status_filters_sections(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    _patch_service(monkeypatch, fake_report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_status"]

    result = await fn(sections=["adapters", "alerts"])
    # Filtered response keeps envelope keys + only requested sections
    assert result["schema_version"] == "1.0"
    assert result["status"] == "ok"
    assert "adapters" in result
    assert "alerts" in result
    # Not requested sections should be absent
    assert "services" not in result
    assert "capabilities" not in result


async def test_ecosystem_status_reports_unknown_sections(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    _patch_service(monkeypatch, fake_report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_status"]

    result = await fn(sections=["nope", "missing"])
    # Unknown names are surfaced, never silently dropped. A caller that
    # asked for a section that does not exist would otherwise read a
    # well-formed but empty report as "everything is fine".
    assert result["invalid_sections"] == ["nope", "missing"]
    assert result["available_sections"] == [
        "services",
        "adapters",
        "workflows",
        "recovery",
        "alerts",
        "capabilities",
        "recommendations",
        "errors",
    ]
    # The aggregate health verdict is not clobbered by the section error.
    assert result["status"] == "ok"
    assert result["schema_version"] == "1.0"
    # Unknown names never appear as sections.
    assert "nope" not in result
    assert "missing" not in result


async def test_ecosystem_status_returns_valid_sections_alongside_unknown(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    _patch_service(monkeypatch, fake_report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_status"]

    result = await fn(sections=["adapters", "pools"])
    # The valid half is delivered...
    assert result["adapters"]
    # ...and the invalid half is named.
    assert result["invalid_sections"] == ["pools"]
    assert "pools" not in result


async def test_ecosystem_status_omits_diagnostics_when_all_sections_valid(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    _patch_service(monkeypatch, fake_report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_status"]

    result = await fn(sections=["adapters", "alerts"])
    assert "invalid_sections" not in result
    assert "available_sections" not in result


def test_section_names_track_the_report_model() -> None:
    """The advertised section list must not drift from the report model."""
    envelope = {
        "schema_version",
        "status",
        "generated_at",
        "duration_ms",
        "request_id",
        "configured_services",
    }
    model_sections = set(EcosystemStatusReport.model_fields) - envelope
    assert set(et_module._SECTION_NAMES) == model_sections


async def test_services_and_errors_request_uses_the_focused_path(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    """``sections=["services", "errors"]`` avoids collecting unrelated sections."""
    service_cls = _patch_service(monkeypatch, fake_report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_status"]

    result = await fn(sections=["services", "errors"])

    service = service_cls.return_value
    service.generate_services_report.assert_awaited_once()
    service.generate_report.assert_not_awaited()
    assert result["services"] == {"session_buddy": {"status": "ok"}}
    assert result["configured_services"] == ["session_buddy"]
    assert result["errors"] == []
    assert "adapters" not in result


async def test_services_alone_uses_the_focused_path(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    service_cls = _patch_service(monkeypatch, fake_report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_status"]

    result = await fn(sections=["services"])

    service = service_cls.return_value
    service.generate_services_report.assert_awaited_once()
    assert result["configured_services"] == ["session_buddy"]


async def test_other_sections_keep_the_full_report(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    """A request naming any other section still collects the full report."""
    service_cls = _patch_service(monkeypatch, fake_report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_status"]

    result = await fn(sections=["services", "adapters"])

    service = service_cls.return_value
    service.generate_report.assert_awaited_once()
    service.generate_services_report.assert_not_awaited()
    assert "configured_services" in result


async def test_ecosystem_status_passes_timeout_to_service(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    service_cls = _patch_service(monkeypatch, fake_report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_status"]

    await fn(timeout_per_section_ms=2500)
    kwargs = service_cls.call_args.kwargs
    assert kwargs["section_timeout_ms"] == 2500


async def test_ecosystem_status_uses_app_as_recovery_provider(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    app = SimpleNamespace(get_recovery_summary=lambda: {"x": 1})
    service_cls = _patch_service(monkeypatch, fake_report, app=app)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_status"]

    await fn()
    assert service_cls.call_args.kwargs["recovery_provider"] is app


async def test_ecosystem_status_recovery_provider_none_when_no_app(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    service_cls = _patch_service(monkeypatch, fake_report, app=None)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_status"]

    await fn()
    assert service_cls.call_args.kwargs["recovery_provider"] is None


async def test_ecosystem_capabilities_returns_all(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    _patch_service(monkeypatch, fake_report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_capabilities"]

    result = await fn()
    assert set(result) == {"code_generation", "code_review", "vector_search"}
    assert result["code_generation"] == {"name": "code_generation", "status": "ok"}


async def test_ecosystem_capabilities_filters_case_insensitively(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    _patch_service(monkeypatch, fake_report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_capabilities"]

    result = await fn(capability="CODE")
    # Both "code_generation" and "code_review" contain "code" (case-insensitive)
    assert set(result) == {"code_generation", "code_review"}
    assert "vector_search" not in result


async def test_ecosystem_capabilities_filter_no_match(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    _patch_service(monkeypatch, fake_report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_capabilities"]

    result = await fn(capability="zzz")
    assert result == {}


async def test_ecosystem_routing_readiness_classifies_adapters(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    _patch_service(monkeypatch, fake_report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_routing_readiness"]

    result = await fn(task_class="CODE_GENERATION")
    assert result["task_class"] == "CODE_GENERATION"
    assert result["overall_status"] == "ok"
    assert result["healthy_count"] == 2  # prefect, agno
    assert result["degraded_count"] == 1  # llamaindex
    # Recommendation picks the first healthy adapter
    assert result["recommendation"] == "Use prefect"
    # Adapter detail fields are present
    assert result["available_adapters"]["prefect"]["status"] == "ok"
    assert result["available_adapters"]["llamaindex"]["degradation_trend"] == "stable"
    assert result["available_adapters"]["agno"]["preference_score"] == 0.5


async def test_ecosystem_routing_readiness_handles_null_degradation_trend(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
    fake_report: MagicMock,
) -> None:
    fake_report.adapters = {
        "p": _adapter("p", "ok", has_trend=False),
        "a": _adapter("a", "ok", has_trend=False),
    }
    _patch_service(monkeypatch, fake_report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_routing_readiness"]

    result = await fn(task_class="X")
    assert result["available_adapters"]["p"]["degradation_trend"] is None


async def test_ecosystem_routing_readiness_no_healthy_adapters(
    stub_mcp: _StubMCP,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report = _make_report(
        overall="unhealthy",
        adapters={
            "p": _adapter("p", "unhealthy"),
            "a": _adapter("a", "degraded"),
        },
        capabilities={},
    )
    _patch_service(monkeypatch, report)
    register_ecosystem_tools(stub_mcp)
    fn = stub_mcp.tools["mahavishnu_ecosystem_routing_readiness"]

    result = await fn(task_class="X")
    assert result["healthy_count"] == 0
    assert result["degraded_count"] == 1
    assert "No healthy adapters" in result["recommendation"]
    assert "X" in result["recommendation"]
