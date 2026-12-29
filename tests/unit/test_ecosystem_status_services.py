"""Tests for the fleet health endpoints and the per-service status report.

The ecosystem status report used to ship an empty ``services`` map: no
call site ever handed the service a config to probe, so the report could
not name a single component's health. These tests pin the fixed
behaviour:

- the ``services:`` config block reaches the settings model under a
  non-colliding internal field, and the shared builder turns it into the
  ``service_configs`` mapping every call site uses;
- the report carries one entry per configured service, with the fields
  the report promises;
- a service that does not answer is reported as down, with the reason,
  and never as healthy;
- the probes run concurrently, so the report costs the slowest probe
  rather than the sum of every timeout.

# req: REQ-FLEETHOOK-003
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import time
from typing import TYPE_CHECKING, Any, Self

import pytest
import yaml

if TYPE_CHECKING:
    from types import TracebackType

from mahavishnu.core.config import (
    DEFAULT_FLEET_SERVICES,
    MahavishnuSettings,
    get_settings,
    reset_settings,
)
from mahavishnu.core.ecosystem_status import (
    CanonicalStatus,
    EcosystemStatusService,
    build_service_configs,
)

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
SETTINGS_YAML = REPO_ROOT / "settings" / "mahavishnu.yaml"


@pytest.fixture
def repo_settings():
    """The settings the repository's own YAML produces (not a double)."""
    reset_settings()
    try:
        yield get_settings()
    finally:
        reset_settings()


class _FakeResponse:
    """The health document the fake client hands back.

    A body that is an exception is raised by ``json()``: that is how a
    health endpoint that answers with something that is not JSON is
    simulated. A status code that is an exception is raised when the
    code is read: that is how a malformed response is simulated.
    """

    def __init__(self, body: Any, status_code: Any = 200) -> None:
        self._body = body
        self._status_code = status_code

    @property
    def status_code(self) -> Any:
        if isinstance(self._status_code, BaseException):
            raise self._status_code
        return self._status_code

    def json(self) -> Any:
        if isinstance(self._body, BaseException):
            raise self._body
        return self._body


class _FakeClients:
    """What the installed fake clients did."""

    def __init__(self) -> None:
        self.intervals: list[tuple[float, float]] = []
        self.closed: list[str] = []
        self.timeouts: list[float] = []


def _install_fake_client(
    monkeypatch: pytest.MonkeyPatch,
    body: Any = None,
    *,
    status_code: Any = 200,
    delay: float = 0.0,
    error: Exception | None = None,
    cause: BaseException | None = None,
    honour_timeout: bool = False,
    broken_for: str | None = None,
    slow_for: str | None = None,
    slow_delay: float = 30.0,
) -> _FakeClients:
    """Replace httpx's client with one that answers without a network.

    ``honour_timeout`` makes the fake behave like a real client: it
    answers after ``delay`` when the delay is inside the timeout it was
    built with, and raises ``TimeoutException`` when it is not.
    Without it the fake ignores the timeout, which is how a section that
    never answers is simulated. ``cause`` is chained under ``error`` the
    way httpx chains the OS error it found underneath, ``broken_for``
    hands one URL a malformed response, and ``slow_for`` hands one URL a
    delay long enough to overrun the section's deadline.
    """
    import httpx2 as httpx

    state = _FakeClients()

    class FakeClient:
        def __init__(self, *args: Any, timeout: Any = None, **kwargs: Any) -> None:
            self._timeout = timeout
            if isinstance(timeout, (int, float)):
                state.timeouts.append(float(timeout))

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(
            self,
            exc_type: type[BaseException] | None,
            exc: BaseException | None,
            tb: TracebackType | None,
        ) -> bool:
            state.closed.append("closed")
            return False

        async def get(self, url: str) -> _FakeResponse:
            started = time.monotonic()
            payload = body if body is not None else {"status": "healthy"}
            wait = slow_delay if slow_for is not None and slow_for in url else delay
            if honour_timeout and self._timeout:
                budget = float(self._timeout)
                if wait and wait < budget:
                    await asyncio.sleep(wait)
                    state.intervals.append((started, time.monotonic()))
                    return self._respond(payload, status_code, broken_for, url)
                await asyncio.sleep(budget)
                raise httpx.TimeoutException("timed out")
            if wait:
                await asyncio.sleep(wait)
            state.intervals.append((started, time.monotonic()))
            if error is not None:
                if cause is not None:
                    raise error from cause
                raise error
            return self._respond(payload, status_code, broken_for, url)

        @staticmethod
        def _respond(
            payload: Any, status_code: Any, broken_for: str | None, url: str
        ) -> _FakeResponse:
            code: Any = status_code
            if broken_for is not None and broken_for in url:
                code = ValueError("malformed response")
            return _FakeResponse(payload, code)

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    return state


def _fake_health_client(monkeypatch: pytest.MonkeyPatch, body: Any) -> _FakeClients:
    """Replace httpx's client with one that answers ``body`` instantly."""
    return _install_fake_client(monkeypatch, body)


class TestServicesConfig:
    """The public ``services:`` block reaches the internal config field."""

    def test_settings_expose_the_services_group(self, repo_settings) -> None:
        endpoints = repo_settings.fleet_services.endpoints
        assert endpoints, "the settings carry no fleet endpoints"
        for name, endpoint in endpoints.items():
            assert endpoint.url.startswith("http"), name
            assert not endpoint.url.endswith("/mcp"), name
            assert not endpoint.url.endswith("/health"), name

    def test_the_public_key_is_aliased_onto_the_internal_field(self) -> None:
        """``services`` is the public key; ``fleet_services`` holds it."""
        settings = MahavishnuSettings(
            services={"endpoints": {"component": {"url": "http://host:1234"}}}
        )
        assert settings.fleet_services.endpoints["component"].url == "http://host:1234"
        # The public key is consumed by the alias, not left behind as an
        # untyped extra.
        assert "services" not in (settings.__pydantic_extra__ or {})

    def test_the_model_default_carries_the_fleet(self) -> None:
        """A settings object built without YAML still knows the fleet."""
        endpoints = MahavishnuSettings().fleet_services.endpoints
        assert set(endpoints) == set(DEFAULT_FLEET_SERVICES)

    def test_the_yaml_block_matches_the_code_default(self) -> None:
        """The committed YAML and the code default must not drift apart."""
        raw = yaml.safe_load(SETTINGS_YAML.read_text())
        block = raw.get("services", {}).get("endpoints", {})
        assert block == DEFAULT_FLEET_SERVICES

    def test_bodai_kit_is_the_last_required_fleet_member(self, repo_settings) -> None:
        endpoint = repo_settings.fleet_services.endpoints["bodai-kit"]
        assert endpoint.url == "http://localhost:8111"
        assert endpoint.required is True
        assert list(repo_settings.fleet_services.endpoints)[-1] == "bodai-kit"

    def test_an_unusable_endpoint_does_not_break_the_load(self) -> None:
        """One bad endpoint is dropped, the rest of the block survives."""
        settings = MahavishnuSettings(
            services={
                "endpoints": {
                    "broken": {"urls": "http://typo:1234"},
                    "fine": {"url": "http://host:1234"},
                }
            }
        )
        endpoints = settings.fleet_services.endpoints
        assert endpoints["fine"].url == "http://host:1234"
        # The typo'd key is dropped, so the endpoint has no url. It is
        # kept in the settings, and the builder leaves it out of the
        # report rather than probing a made-up path.
        assert endpoints["broken"].url == ""

    def test_an_endpoint_the_probe_cannot_fetch_is_dropped(self) -> None:
        """A url the probe cannot fetch is refused, and the load survives.

        The probe speaks HTTP: it GETs ``<url>/health``. A scheme it does
        not speak, a url with no host, and a url carrying credentials are
        all refused at construction, so none of them can reach the probe.
        """
        settings = MahavishnuSettings(
            services={
                "endpoints": {
                    "wrong-scheme": {"url": "ftp://host:21"},
                    "no-host": {"url": "http://"},
                    "credentials": {"url": "http://user:pass@host:1234"},
                    "fine": {"url": "http://host:1234"},
                }
            }
        )
        endpoints = settings.fleet_services.endpoints
        assert "fine" in endpoints
        for name in ("wrong-scheme", "no-host", "credentials"):
            assert name not in endpoints, name


class TestSharedBuilder:
    """``build_service_configs`` is the one source of the service configs."""

    def test_it_returns_the_configured_base_urls(self, repo_settings) -> None:
        configs = build_service_configs(repo_settings)
        endpoints = repo_settings.fleet_services.endpoints
        assert set(configs) == set(endpoints)
        for name, cfg in configs.items():
            assert cfg["url"] == endpoints[name].url
            assert cfg["required"] == endpoints[name].required
            assert cfg["timeout_s"] == endpoints[name].timeout_s

    def test_a_service_without_a_url_is_left_out(self) -> None:
        settings = MahavishnuSettings(
            services={
                "endpoints": {
                    "configured": {"url": "http://host:1234"},
                    "unconfigured": {"url": ""},
                }
            }
        )
        configs = build_service_configs(settings)
        assert set(configs) == {"configured"}

    def test_it_reads_the_shared_settings_when_given_none(self, repo_settings) -> None:
        assert build_service_configs() == build_service_configs(repo_settings)


class TestReportShape:
    """The report carries a real entry for every configured service."""

    async def test_report_carries_one_entry_per_configured_service(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The guard: an empty services map fails this test.

        The expectation is the fleet itself, not the builder's own
        output, so a builder that returns nothing cannot satisfy it by
        agreeing with itself.
        """
        _fake_health_client(
            monkeypatch,
            {"status": "healthy", "version": "1.2.3", "latency_ms": 42},
        )
        configs = build_service_configs(MahavishnuSettings())
        report = await EcosystemStatusService(service_configs=configs).generate_report()

        assert set(report.services) == set(DEFAULT_FLEET_SERVICES)
        for name, service in report.services.items():
            assert service.status is CanonicalStatus.OK, name
            assert service.reachable is True, name
            assert service.version == "1.2.3", name
            assert service.latency_ms == 42, name
            assert service.last_check is not None, name
            assert service.error is None, name

    async def test_a_service_that_is_not_configured_never_appears(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _fake_health_client(monkeypatch, {"status": "healthy"})
        report = await EcosystemStatusService(
            service_configs={"configured": {"url": "http://host:1234"}}
        ).generate_report()

        assert set(report.services) == {"configured"}

    async def test_the_report_says_so_when_a_service_is_down(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A component that cannot be reached is reported as down."""
        report = await EcosystemStatusService(
            service_configs={
                "closed": {"url": "http://127.0.0.1:1", "timeout_s": 2},
            }
        ).generate_report()

        service = report.services["closed"]
        assert service.reachable is False
        assert service.status is not CanonicalStatus.OK
        assert service.error is not None
        assert "refused" in service.error
        assert service.last_check is not None


class TestFailureReasons:
    """A failure says what went wrong, not just that it did."""

    async def test_a_timeout_is_not_a_refused_connection(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import httpx2 as httpx

        _install_fake_client(monkeypatch, error=httpx.TimeoutException("timed out"))

        report = await EcosystemStatusService(
            service_configs={"slow": {"url": "http://host:1234", "timeout_s": 3}}
        ).generate_report()

        service = report.services["slow"]
        assert service.reachable is False
        assert service.error is not None
        assert "timeout" in service.error
        assert "refused" not in service.error

    async def test_an_unrecognised_response_is_reported_as_such(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A component that answered is reachable, even if it is silent."""
        _fake_health_client(monkeypatch, {"detail": "not a health document"})
        report = await EcosystemStatusService(
            service_configs={"odd": {"url": "http://host:1234"}}
        ).generate_report()

        service = report.services["odd"]
        assert service.reachable is True
        assert service.status is CanonicalStatus.DEGRADED
        assert service.error is not None
        assert "unrecognised response" in service.error

    async def test_a_warming_up_component_keeps_its_canonical_status(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Oneiric's warming_up is part of the vocabulary, not a failure."""
        _fake_health_client(monkeypatch, {"status": "warming_up"})
        report = await EcosystemStatusService(
            service_configs={"warming": {"url": "http://host:1234"}}
        ).generate_report()

        service = report.services["warming"]
        assert service.reachable is True
        assert service.status is CanonicalStatus.WARMING_UP
        assert service.error is None

    async def test_a_status_outside_the_vocabulary_is_named(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A status nobody defined is unknown, and its value is named."""
        _fake_health_client(monkeypatch, {"status": "something_weird"})
        report = await EcosystemStatusService(
            service_configs={"odd": {"url": "http://host:1234"}}
        ).generate_report()

        service = report.services["odd"]
        assert service.reachable is True
        assert service.status is CanonicalStatus.UNKNOWN
        assert service.error is not None
        assert "something_weird" in service.error

    async def test_an_unreachable_required_service_does_not_read_as_ok(
        self,
    ) -> None:
        """The overall verdict must not say "ok" while a required
        component is down."""
        report = await EcosystemStatusService(
            service_configs={
                "required-down": {
                    "url": "http://127.0.0.1:1",
                    "required": True,
                    "timeout_s": 2,
                },
            }
        ).generate_report()

        assert report.status is not CanonicalStatus.OK
        assert report.status in (
            CanonicalStatus.DEGRADED,
            CanonicalStatus.UNHEALTHY,
        )


class TestEnvOverrides:
    """An env var named after either field must not crash the load."""

    def _load_with(self, monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> Any:
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        reset_settings()
        try:
            return get_settings()
        finally:
            reset_settings()

    def test_the_fleet_services_spelling_loads(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The internal field's name is the spelling an operator will try."""
        settings = self._load_with(
            monkeypatch,
            {"MAHAVISHNU_FLEET_SERVICES__ENDPOINTS__probe__URL": "http://probe:1111"},
        )
        assert settings.fleet_services.endpoints["probe"].url == "http://probe:1111"

    def test_the_services_spelling_loads(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The public spelling configures the same endpoint."""
        settings = self._load_with(
            monkeypatch,
            {"MAHAVISHNU_SERVICES__ENDPOINTS__probe__URL": "http://probe:2222"},
        )
        assert settings.fleet_services.endpoints["probe"].url == "http://probe:2222"

    def test_a_stray_key_does_not_crash_the_load(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A typo under the field is dropped, not raised.

        The construction of the settings model sits outside the loader's
        try/except, so a ValidationError here would take down the MCP
        server, the CLI and the TUI at once.
        """
        settings = self._load_with(
            monkeypatch, {"MAHAVISHNU_FLEET_SERVICES__BOGUS": "x"}
        )
        assert "bogus" not in settings.fleet_services.endpoints
        assert settings.fleet_services.endpoints["session-buddy"].url


class TestReachableAndStatusCode:
    """``reachable`` is transport-level; the status code is a floor."""

    async def test_a_503_with_an_html_body_is_reachable_and_degraded(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The component answered: it is up, not unreachable."""
        _install_fake_client(monkeypatch, ValueError("not json"), status_code=503)
        report = await EcosystemStatusService(
            service_configs={"a": {"url": "http://host:1234"}}
        ).generate_report()

        service = report.services["a"]
        assert service.reachable is True
        assert service.status is CanonicalStatus.DEGRADED
        assert service.error is not None
        assert "unrecognised response" in service.error

    async def test_a_503_that_claims_healthy_cannot_read_ok(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The status code is a floor: the body cannot talk it up."""
        _install_fake_client(monkeypatch, {"status": "healthy"}, status_code=503)
        report = await EcosystemStatusService(
            service_configs={"a": {"url": "http://host:1234"}}
        ).generate_report()

        service = report.services["a"]
        assert service.reachable is True
        assert service.status is CanonicalStatus.DEGRADED
        assert service.status is not CanonicalStatus.OK
        assert service.error is not None
        assert "503" in service.error

    async def test_a_200_without_a_status_is_reachable_and_degraded(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_client(monkeypatch, {"detail": "no status here"}, status_code=200)
        report = await EcosystemStatusService(
            service_configs={"a": {"url": "http://host:1234"}}
        ).generate_report()

        service = report.services["a"]
        assert service.reachable is True
        assert service.status is CanonicalStatus.DEGRADED
        assert service.error is not None
        assert "unrecognised response" in service.error

    async def test_a_200_with_a_readable_status_keeps_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A 2xx answer keeps the status the body reports."""
        _install_fake_client(
            monkeypatch, {"status": "degraded", "version": "1.2.3"}, status_code=200
        )
        report = await EcosystemStatusService(
            service_configs={"a": {"url": "http://host:1234"}}
        ).generate_report()

        service = report.services["a"]
        assert service.reachable is True
        assert service.status is CanonicalStatus.DEGRADED
        assert service.version == "1.2.3"
        assert service.error is None


class TestConnectionReasons:
    """A name that does not resolve is not a refused connection."""

    async def test_a_name_that_does_not_resolve_is_named(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import socket

        import httpx2 as httpx

        _install_fake_client(
            monkeypatch,
            error=httpx.ConnectError("nodename nor servname provided"),
            cause=socket.gaierror(8, "nodename nor servname provided"),
        )
        report = await EcosystemStatusService(
            service_configs={"a": {"url": "http://typo.invalid:1234"}}
        ).generate_report()

        service = report.services["a"]
        assert service.reachable is False
        assert service.error == "host not found"

    async def test_a_refused_connection_says_so(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import httpx2 as httpx

        _install_fake_client(
            monkeypatch, error=httpx.ConnectError("All connection attempts failed")
        )
        report = await EcosystemStatusService(
            service_configs={"a": {"url": "http://127.0.0.1:1"}}
        ).generate_report()

        service = report.services["a"]
        assert service.reachable is False
        assert service.error == "connection refused"


class TestSectionBudget:
    """The section budget is honoured, and the map survives it."""

    async def test_a_section_that_overruns_becomes_an_error_entry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A section that never answers is an error, not a hang."""
        _install_fake_client(monkeypatch, delay=30.0)
        report = await EcosystemStatusService(
            section_timeout_ms=200,
            service_configs={"slow": {"url": "http://host:1234", "timeout_s": 30.0}},
        ).generate_report()

        assert [error.section for error in report.errors] == ["services"]
        assert "budget" in report.errors[0].message

    async def test_the_services_map_survives_a_tight_budget(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A tight budget clamps the probes, not the section.

        The map comes back whole, with the slow component reported as a
        timeout: an honest map beats an empty section.
        """
        _install_fake_client(monkeypatch, honour_timeout=True)
        report = await EcosystemStatusService(
            section_timeout_ms=250,
            service_configs={
                "slow": {"url": "http://host:1", "timeout_s": 5.0},
                "other": {"url": "http://host:2", "timeout_s": 5.0},
            },
        ).generate_report()

        assert report.errors == []
        assert set(report.services) == {"slow", "other"}
        for service in report.services.values():
            assert service.reachable is False
            assert service.error is not None
            assert "timeout" in service.error

    async def test_a_cut_off_section_closes_its_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Cancelling the section must close the client, not leak it."""
        state = _install_fake_client(monkeypatch, delay=30.0)
        report = await EcosystemStatusService(
            section_timeout_ms=200,
            service_configs={"slow": {"url": "http://host:1234", "timeout_s": 30.0}},
        ).generate_report()

        assert report.errors, "the section should have been cut off"
        assert state.closed, "the client was not closed"

    async def test_the_default_budget_exceeds_the_slowest_probe(self) -> None:
        """The default must not cut the services section off.

        The fleet's endpoints allow 5 s each; a budget at or below that
        loses the map in the default configuration.
        """
        service = EcosystemStatusService()
        assert service.section_timeout_ms / 1000 > 5
        assert service._probe_limits(5.0) == (5.0, False)


class TestBudgetClamp:
    """The budget must not turn a slow answer into a false "down"."""

    async def test_a_component_that_answers_inside_its_timeout_is_ok(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A component that answers inside its own timeout is not down.

        A component that answers after 0.15 s with a configured timeout
        of 0.5 s, under a budget of 500 ms: the budget must leave the
        probe enough room to see the answer.
        """
        _install_fake_client(monkeypatch, delay=0.15, honour_timeout=True)
        report = await EcosystemStatusService(
            section_timeout_ms=500,
            service_configs={"slow": {"url": "http://host:1", "timeout_s": 0.5}},
        ).generate_report()

        service = report.services["slow"]
        assert service.status is CanonicalStatus.OK
        assert service.reachable is True
        assert service.error is None

    def test_the_probe_cap_reserves_the_margin(self) -> None:
        """The cap is the budget less the margin, not half the budget.

        The margin is what absorbs the transport's warm-up: the first
        request in a process overshoots its own timeout, and a cap of
        half the budget would leave the section's deadline to fire
        before the probe reported.
        """
        roomy = EcosystemStatusService(section_timeout_ms=15000)
        assert roomy._probe_limits(5.0) == (5.0, False)

        tight = EcosystemStatusService(section_timeout_ms=5000)
        # The margin is at least a second: a 3 s component still fits.
        assert tight._probe_limits(5.0) == (4.0, True)

    async def test_the_budget_timeout_is_not_the_components_own_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The two timeouts are told apart.

        A component that exceeded its own timeout is slow. A probe the
        budget cut short is the caller's budget. The report has to say
        which, because the banner shows the text.
        """
        _install_fake_client(monkeypatch, delay=0.0, honour_timeout=True)
        own = await EcosystemStatusService(
            section_timeout_ms=15000,
            service_configs={"slow": {"url": "http://host:1", "timeout_s": 0.2}},
        ).generate_report()

        _install_fake_client(monkeypatch, delay=0.0, honour_timeout=True)
        clamped = await EcosystemStatusService(
            section_timeout_ms=500,
            service_configs={"slow": {"url": "http://host:1", "timeout_s": 5.0}},
        ).generate_report()

        own_error = own.services["slow"].error
        clamped_error = clamped.services["slow"].error
        assert own_error is not None
        assert clamped_error is not None
        assert own_error != clamped_error
        assert "timeout after" in own_error
        assert "budget" in clamped_error


class TestMalformedResponse:
    """One malformed response costs one entry, not the section."""

    async def test_a_response_without_a_status_code_is_not_verified_healthy(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A missing status code is not evidence of health.

        The HTTP layer exists to be able to overrule the body; when it
        is silent there is no evidence of health either, so the
        component cannot read ok. It answered, so it is reachable.
        """
        _install_fake_client(
            monkeypatch, {"status": "healthy", "version": "1.2.3"}, status_code=None
        )
        report = await EcosystemStatusService(
            service_configs={"a": {"url": "http://host:1"}}
        ).generate_report()

        service = report.services["a"]
        assert service.status is CanonicalStatus.DEGRADED
        assert service.status is not CanonicalStatus.OK
        assert service.reachable is True
        assert service.error is not None
        assert "no HTTP status code" in service.error
        assert service.version == "1.2.3"

    async def test_one_malformed_response_costs_one_entry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The other components still report their health."""
        _install_fake_client(monkeypatch, broken_for="broken")
        report = await EcosystemStatusService(
            service_configs={
                "broken": {"url": "http://broken:1"},
                "fine": {"url": "http://fine:2"},
            }
        ).generate_report()

        assert set(report.services) == {"broken", "fine"}
        broken = report.services["broken"]
        assert broken.status is CanonicalStatus.UNKNOWN
        assert broken.reachable is False
        assert broken.error is not None
        assert "probe failed" in broken.error
        assert report.services["fine"].status is CanonicalStatus.OK


class TestBudgetMargin:
    """The margin has to dominate the transport's warm-up."""

    async def test_the_margin_leaves_room_for_the_warm_up(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A 5 s budget still lets a 3 s component answer.

        The first request in a process overshoots its own timeout by a
        couple of hundred milliseconds, and that overshoot happens
        outside the per-operation timeout. The margin must absorb it,
        or the section's own deadline fires before the probe reports.
        """
        _install_fake_client(monkeypatch, delay=0.3, honour_timeout=True)
        service = EcosystemStatusService(
            section_timeout_ms=5000,
            service_configs={"slow": {"url": "http://host:1", "timeout_s": 5}},
        )
        report = await service.generate_report()

        entry = report.services["slow"]
        assert entry.status is CanonicalStatus.OK
        assert entry.reachable is True
        assert entry.error is None
        # The margin is at least a second, whatever the budget is.
        budget_s = service.section_timeout_ms / 1000
        assert budget_s - service._probe_limits(5.0)[0] >= 1.0


class TestSectionCutOff:
    """A section cut off mid-probe still returns what it had."""

    async def test_the_map_is_never_short_after_a_cut_off(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The components that reported are kept; the rest are named.

        One probe that overruns the deadline must not cost the other
        components their health, and no component may be missing from
        the map without a reason.
        """
        _install_fake_client(monkeypatch, slow_for="slow", slow_delay=30.0)
        report = await EcosystemStatusService(
            section_timeout_ms=500,
            service_configs={
                "fast": {"url": "http://fast:1"},
                "slow": {"url": "http://slow:2"},
            },
        ).generate_report()

        assert set(report.services) == {"fast", "slow"}
        assert report.services["fast"].status is CanonicalStatus.OK
        cut_off = report.services["slow"]
        assert cut_off.status is CanonicalStatus.UNKNOWN
        assert cut_off.reachable is False
        assert cut_off.error is not None
        assert "cut off by the section budget of 500ms" in cut_off.error
        # The section says it was cut off, and the map is still there.
        assert [error.section for error in report.errors] == ["services"]

    async def test_a_cut_off_section_closes_its_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Cancelling the section must close the client, not leak it."""
        state = _install_fake_client(monkeypatch, slow_for="slow", slow_delay=30.0)
        await EcosystemStatusService(
            section_timeout_ms=500,
            service_configs={"slow": {"url": "http://slow:2"}},
        ).generate_report()

        assert state.closed, "the client was not closed"


class TestConcurrentProbes:
    """The probes run at the same time, not one after the other."""

    async def test_the_probes_overlap(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Every probe is in flight at the same time.

        Asserting the overlap directly (rather than only a wall-clock
        bound) is what makes this a concurrency test: a sequential
        implementation cannot have all five intervals open at once.
        """
        intervals = _install_fake_client(monkeypatch, delay=0.4).intervals

        configs = {
            f"service-{index}": {"url": f"http://host:{index}", "timeout_s": 5}
            for index in range(5)
        }
        started = time.monotonic()
        report = await EcosystemStatusService(service_configs=configs).generate_report()
        elapsed = time.monotonic() - started

        assert set(report.services) == set(configs)
        assert len(intervals) == 5
        latest_start = max(start for start, _ in intervals)
        earliest_end = min(end for _, end in intervals)
        assert latest_start < earliest_end, "the probes did not overlap"
        # Five sequential 0.4s probes would cost 2s; running them at the
        # same time costs about one probe.
        assert elapsed < 1.0, f"the probes did not run concurrently ({elapsed:.2f}s)"


class TestTheProbeFetchesOnlyTheConfiguredUrl:
    """The probe fetches one configured url, and nothing else.

    The url is the operator's own configuration -- the committed
    ``services:`` block, the gitignored local one, or the process's
    environment -- and nothing that arrives at request time reaches it.
    That is the whole trust model: there is no untrusted input path, so
    the probe fetches what the operator wrote rather than from an
    allowlist of addresses (every fleet component runs on loopback by
    design).
    """

    async def test_a_redirect_is_not_followed(self) -> None:
        """A redirect must not turn the probe into a fetch of another address.

        This needs a real client: a fake cannot follow or refuse to
        follow, so it cannot tell the two behaviours apart.
        """
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading

        hits: list[str] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                hits.append(self.path)
                if self.path.endswith("/health"):
                    self.send_response(302)
                    self.send_header("Location", "/target")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = b'{"status": "healthy"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            report = await EcosystemStatusService(
                service_configs={
                    "redirecting": {
                        "url": f"http://127.0.0.1:{port}",
                        "required": False,
                        "timeout_s": 5,
                    }
                }
            ).generate_report()
        finally:
            server.shutdown()
            server.server_close()

        assert "/target" not in hits, "the probe followed a redirect"
        entry = report.services["redirecting"]
        # The 302 was read as a response, not as a health document: the
        # component did not report healthy, because it never got to.
        assert entry.status is not CanonicalStatus.OK
        assert entry.error, "the redirect was reported without a reason"


class TestConfiguredOrder:
    """The services map and its configured order are deterministic."""

    async def test_services_are_returned_in_configured_order(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The map reads in configured order, not probe-completion order.

        The first configured service answers last; without the ordering
        pass it would land at the end of the returned map.
        """
        _install_fake_client(
            monkeypatch,
            slow_for="mahavishnu",
            slow_delay=0.3,
        )
        report = await EcosystemStatusService(
            service_configs={
                "mahavishnu": {
                    "url": "http://slow-mahavishnu:1",
                    "timeout_s": 5,
                },
                "session-buddy": {"url": "http://fast-buddy:2", "timeout_s": 5},
            }
        ).generate_report()

        assert list(report.services) == ["mahavishnu", "session-buddy"]
        assert report.configured_services == ["mahavishnu", "session-buddy"]

    async def test_default_fleet_keeps_its_declared_order(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The default fleet's report order is DEFAULT_FLEET_SERVICES, Bodai-Kit last."""
        _fake_health_client(monkeypatch, {"status": "healthy"})
        configs = build_service_configs(MahavishnuSettings())
        report = await EcosystemStatusService(service_configs=configs).generate_report()

        assert list(report.services) == list(DEFAULT_FLEET_SERVICES)
        assert report.configured_services == list(DEFAULT_FLEET_SERVICES)
        assert report.configured_services[-1] == "bodai-kit"

    async def test_a_non_default_fleet_uses_its_own_order(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A custom fleet keeps the order it was configured in."""
        _fake_health_client(monkeypatch, {"status": "healthy"})
        settings = MahavishnuSettings(
            services={
                "endpoints": {
                    "zeta": {"url": "http://zeta:1"},
                    "alpha": {"url": "http://alpha:2"},
                    "mid": {"url": "http://mid:3"},
                }
            }
        )
        configs = build_service_configs(settings)
        report = await EcosystemStatusService(service_configs=configs).generate_report()

        assert list(report.services) == ["zeta", "alpha", "mid"]
        assert report.configured_services == ["zeta", "alpha", "mid"]


class TestFocusedServicesReport:
    """The focused services/errors read probes the fleet and nothing else."""

    async def test_successful_focused_report(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _fake_health_client(monkeypatch, {"status": "healthy"})
        report = await EcosystemStatusService(
            service_configs={
                "a": {"url": "http://a:1"},
                "b": {"url": "http://b:2"},
            }
        ).generate_services_report()

        assert list(report.services) == ["a", "b"]
        assert report.configured_services == ["a", "b"]
        assert report.status is CanonicalStatus.OK
        assert report.errors == []
        # An uncollected adapters section is not reported as "no adapters".
        assert not any(rec.component == "adapters" for rec in report.recommendations)

    async def test_a_cut_off_keeps_the_partial_map_in_configured_order(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_fake_client(monkeypatch, slow_for="slow", slow_delay=30.0)
        report = await EcosystemStatusService(
            section_timeout_ms=300,
            service_configs={
                "slow": {"url": "http://slow:2"},
                "fast": {"url": "http://fast:1"},
            },
        ).generate_services_report()

        assert list(report.services) == ["slow", "fast"]
        assert report.configured_services == ["slow", "fast"]
        assert report.services["fast"].status is CanonicalStatus.OK
        assert report.services["slow"].reachable is False
        assert [error.section for error in report.errors] == ["services"]
        assert report.status is not CanonicalStatus.OK

    async def test_a_slow_unrelated_section_cannot_starve_the_services_read(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A hanging workflow provider is never awaited by the focused path."""
        _fake_health_client(monkeypatch, {"status": "healthy"})

        class HangingWorkflowProvider:
            async def list_workflows(self, limit: int = 100) -> list[dict[str, Any]]:
                await asyncio.sleep(30)
                return []

        service = EcosystemStatusService(
            service_configs={"a": {"url": "http://a:1"}},
            workflow_provider=HangingWorkflowProvider(),
        )
        started = time.monotonic()
        report = await asyncio.wait_for(service.generate_services_report(), timeout=2.0)
        elapsed = time.monotonic() - started

        assert list(report.services) == ["a"]
        assert elapsed < 1.0
