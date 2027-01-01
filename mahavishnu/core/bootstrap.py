"""Bootstrap helpers for MahavishnuApp.

These helpers keep the application class focused on wiring and delegation
while preserving the existing initialization and recovery behavior.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from .config import (
    MahavishnuSettings,
    _mahavishnu_env_overlay,
    _merge_env_overlay,
)
from .errors import ConfigurationError, ValidationError
from .mcp_bridge import DEFAULT_SUBSTRATE_MCP_URL
from .repository_surface import validate_path
from .self_heal import HealRecordStore
from .self_heal.record_store import HEAL_RECORD_STATE_PATH

if TYPE_CHECKING:
    from .state_backends.mcp import MCPStateBackend

logger = logging.getLogger(__name__)


def configure_logging(config: MahavishnuSettings | None = None) -> None:
    """Re-assert the process log level after third-party import side effects.

    This is an entry-point call, not an import side effect. The fleet
    logging contract (``docs/decisions/2026-12-30-bodai-logging-contract.md``)
    says only an entry point configures logging: a library never calls
    ``configure_logging``, ``basicConfig``, ``dictConfig`` or
    ``structlog.configure`` at import time, and a host that already owns
    root handlers keeps them. ``mahavishnu/core/app.py`` and
    ``mahavishnu/mcp/lifecycle.py`` call this helper explicitly; importing
    this module configures nothing, which
    ``tests/unit/test_logging_configuration.py`` pins in a fresh interpreter.

    Why this exists (2026-10-24):

    ``crackerjack/__init__.py`` used to call, at *import* time::

        structlog.configure(
            wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING),
            cache_logger_on_first_use=True,
        )

    Its own comment said it silences structlog "so oneiric's later
    ``configure_logging(DEBUG)`` call takes effect normally" -- i.e. it
    relies on oneiric reconfiguring structlog afterwards. But
    ``oneiric.core.logging.configure_logging`` is only ever called from
    an entry point, never from a library import. A *library* consumer
    (mahavishnu's MCP server) never runs such an entry point, so
    structlog stayed pinned at WARNING for the life of the process.

    The consequences were silent and total:

    - every structlog INFO/DEBUG in mahavishnu was dropped;
    - the stdlib root logger had no handlers and sat at WARNING, so
      every ``logging.getLogger(__name__).info(...)`` was dropped too
      (224 modules under ``mahavishnu/``).

    That is how a change-point tick loop that had *never once run* was
    invisible: the lifecycle could not say "started" and the detector
    could not say "drift detected", so ``drift_detected_total`` reading
    zero was the only honest signal and nothing was watching it.

    2026-12-30 (Bodai logging standardization,
    ``docs/plans/2026-12-30-bodai-logging-standardization.md``): crackerjack
    no longer mutates logging at import. Task 4 of that plan deleted the
    block above from ``crackerjack/__init__.py`` and moved the quieting
    into its CLI entry point
    (``crackerjack.services.logging.configure_cli_logging``); Task 5 made
    ``crackerjack.services.logging.get_logger`` configure-free -- it
    returns ``structlog.get_logger(name)`` and never calls
    ``structlog.configure``. The re-assert below therefore repairs no live
    import side effect today; it stays as a defensive level re-assert for
    the next third-party import that does the same thing.

    This restores the level the operator asked for, plus a stdlib root
    handler so the 224 stdlib-logging modules become visible too -- and
    only when the host has none, because the ``if not root.handlers``
    guard below keeps the handlers a host already installed.

    The stdlib sink is stderr: ``logging.basicConfig`` with no
    ``stream`` argument installs its ``StreamHandler`` on
    ``sys.stderr``. structlog's logger factory and processors are left
    alone, so structlog keeps whichever sink it was already
    configured with -- its default ``PrintLoggerFactory`` writes to
    stdout -- and the rendering is unchanged. launchd sends the two
    streams to separate files: stdout to
    ``~/.local/state/mcp/logs/mahavishnu.log``, stderr to
    ``~/.local/state/mcp/logs/mahavishnu.err``. The structlog lines
    operators read are therefore in ``mahavishnu.log``. Rule 4's
    stdout prohibition binds a library, hook or plugin; an entry point
    keeps the sink its operators already read. Machine-readable logs
    come from oneiric's ``LoggingConfig(emit_json=True)`` via
    ``oneiric.core.logging.configure_logging``, which this helper
    deliberately does not call (see below).

    Oneiric's own ``configure_logging`` is deliberately NOT called here.
    It would honour oneiric's ``logging`` settings block, but it also
    switches the renderer to oneiric's house style (ANSI colours, a
    ``service.name`` kwarg, and JSON when ``emit_json`` is set). That
    is a visible change to every line operators already read. This
    helper restores the *level* -- the thing that was broken -- and
    leaves the rendering exactly as it is.
    """
    try:
        import structlog

        level_name = str(
            getattr(config, "log_level", None)
            or os.environ.get("ONEIRIC_LOG_LEVEL")
            or "INFO"
        ).upper()
        level = getattr(logging, level_name, logging.INFO)

        # structlog: re-assert the level a third-party import may have
        # lowered (historically crackerjack's import-time block, removed
        # in the logging standardisation). The processors are left
        # alone, so the rendering is unchanged.
        structlog.configure(
            wrapper_class=structlog.make_filtering_bound_logger(level),
            cache_logger_on_first_use=True,
        )

        # stdlib: install a root handler so the 224 modules under
        # ``mahavishnu/`` that use ``logging.getLogger(__name__)`` are
        # visible at the same level. Without a root handler the stdlib
        # root logger sits at WARNING with no handlers, so every INFO
        # line is dropped.
        root = logging.getLogger()
        if not root.handlers:
            logging.basicConfig(
                level=level,
                format="%(asctime)s [%(levelname)-8s] %(name)s - %(message)s",
                force=True,
            )
        else:
            # A root handler already exists (oneiric's ``basicConfig``,
            # say). Don't replace it -- but do make sure the level
            # actually lets INFO through: a root logger at WARNING
            # filters the record before any handler sees it, and a
            # handler pinned above the target drops it too.
            root.setLevel(level)
            for handler in root.handlers:
                if handler.level > level:
                    handler.setLevel(level)
    except (ImportError, ValueError, TypeError) as exc:
        # Never block startup on logging setup.
        logger.warning("Failed to configure logging: %s", exc)


def _filter_to_model(data: dict[str, Any], model_cls: Any) -> dict[str, Any]:
    """Recursively filter ``data`` to keep only fields that ``model_cls`` accepts.

    OneiricSettings and MahavishnuSettings share some top-level keys
    (``adapters``, ``services``, ``tasks``, ``workflows``, etc.) but their
    nested schemas diverge. Nested models in MahavishnuSettings use
    ``extra="forbid"``, so passing the OneiricSettings nested dict
    unmodified trips the validator. This helper walks the model schema
    and drops any nested field the target model doesn't declare.
    """
    if not isinstance(data, dict):
        return {}
    from pydantic import BaseModel as _BaseModel

    result: dict[str, Any] = {}
    for k, v in data.items():
        if k not in model_cls.model_fields:
            continue
        field_info = model_cls.model_fields[k]
        annotation = field_info.annotation
        if (
            isinstance(v, dict)
            and isinstance(annotation, type)
            and issubclass(annotation, _BaseModel)
        ):
            v = _filter_to_model(v, annotation)
        result[k] = v
    return result


def load_config() -> MahavishnuSettings:
    """Load configuration from Oneiric-compatible sources.

    Uses ``oneiric.core.config.load_settings`` for the layered YAML/XDG
    discovery, then constructs ``MahavishnuSettings`` from the merged
    dict (filtering to ``MahavishnuSettings.model_fields`` so unknown
    oneiric fields don't trip Pydantic's ``extra="forbid"`` validators).

    Env vars (via ``MAHAVISHNU_*`` prefix) are applied as an overlay on
    the merged dict BEFORE construction, because
    ``MahavishnuSettings(**data)`` passes the YAML as *init* kwargs and
    pydantic-settings gives init kwargs a HIGHER source priority than
    env vars. Without the overlay the YAML silently wins, and every
    ``MAHAVISHNU_*`` override of a YAML-defined key is ignored -- which
    is the opposite of the documented precedence (defaults -> YAML ->
    env vars) and left ``MAHAVISHNU_WORKERS__ENABLED=false`` unable to
    disable worker orchestration.

    The oneiric dependency is imported inside the function to avoid a
    circular import at module load time (mahavishnu's bootstrap is
    imported during oneiric configuration in some test paths).
    """
    from oneiric.core.config import load_settings as _oneiric_load

    try:
        settings_obj = _oneiric_load(
            path=None,
            project_name="mahavishnu",
            project_root=Path(__file__).resolve().parent.parent.parent,
        )
        merged = {
            k: v
            for k, v in settings_obj.model_dump().items()
            if k in MahavishnuSettings.model_fields and v is not None
        }
        # The public ``services:`` block (the fleet's health endpoints) lands
        # in Oneiric's own ``services`` layer, because Oneiric declares that
        # field for its registry schema. The filter above keeps only names
        # ``MahavishnuSettings`` declares, and the field is named
        # ``fleet_services``, so the operator's block never reaches the model
        # through this path. Copy that layer's extras -- the operator's part
        # of it -- onto the internal field, exactly as ``get_settings`` does.
        # Without this, ``app.config`` carries the model default while the
        # report (which reads ``get_settings``) carries the operator's block.
        service_extras = (
            getattr(getattr(settings_obj, "services", None), "__pydantic_extra__", None)
            or {}
        )
        if service_extras:
            merged["fleet_services"] = dict(service_extras)
        relevant_data = _filter_to_model(merged, MahavishnuSettings)
        _merge_env_overlay(relevant_data, _mahavishnu_env_overlay())
        return MahavishnuSettings(**relevant_data)
    except Exception as exc:  # bootstrap init — broad catch wraps any construction failure into ConfigurationError
        raise ConfigurationError(
            message=f"Failed to load configuration: {exc}",
            details={"error": str(exc), "error_type": type(exc).__name__},
        ) from exc


def _resolve_repos_path(app: Any) -> Path:
    """Resolve the canonical repository manifest path.

    ``settings/repos.yaml`` was retired on 2026-11-22. It was a second copy
    of the same catalog under a name that also existed in another
    repository, and nothing read it. There is exactly one manifest path now.

    # Implements: REQ-FLEETREG-001
    """
    primary_path = validate_path(app.config.repos_path).expanduser()

    if primary_path.exists():
        return primary_path
    raise ConfigurationError(
        message=f"No repository configuration found. Tried: {primary_path}",
        details={
            "repos_path": str(primary_path),
            "suggestion": (
                "Create settings/ecosystem.yaml with repository configurations"
            ),
        },
    )


def _load_raw_yaml(repos_path: Path) -> Any:
    try:
        with repos_path.open() as f:
            return yaml.safe_load(f)
    except yaml.YAMLError as exc:
        raise ConfigurationError(
            message=f"Invalid YAML in {repos_path.name}: {exc}",
            details={"repos_path": str(repos_path), "error": str(exc)},
        ) from exc


def _parse_repos_config_file(repos_path: Path) -> dict:
    try:
        raw_config = _load_raw_yaml(repos_path)
        if not isinstance(raw_config, dict) or "repos" not in raw_config:
            raise ConfigurationError(
                message=f"Invalid repository config: missing 'repos' key in {repos_path.name}",
                details={"repos_path": str(repos_path)},
            )
        return raw_config
    except ConfigurationError:
        raise
    except Exception as exc:  # bootstrap init — broad catch wraps manifest failure into ConfigurationError
        raise ConfigurationError(
            message=f"Failed to load {repos_path.name}: {exc}",
            details={"repos_path": str(repos_path), "error": str(exc)},
        ) from exc


def load_repos(app: Any) -> None:
    """Load repository configurations from the canonical manifest."""
    repos_path = _resolve_repos_path(app)
    raw_config = _parse_repos_config_file(repos_path)

    app.roles_config = raw_config.get("roles", [])
    app.repos_config = {"repos": raw_config["repos"], "roles": app.roles_config}

    logger.info(
        "Loaded %d repositories from %s",
        len(raw_config.get("repos", [])),
        repos_path.name,
    )


def _register_component_endpoint(
    mcp_state: MCPStateBackend | None, component_name: str, mcp_url: str
) -> None:
    """Write this component's MCP endpoint URL to MCP for Akosha to discover.

    Key: component_endpoint/{component_name}
    Value: MCP server URL string
    """
    import asyncio

    if mcp_state is None:
        logger.warning(
            "Phase 0: cannot register %s endpoint — MCP state not available",
            component_name,
        )
        return

    key = f"component_endpoint/{component_name}"
    try:
        asyncio.get_running_loop()
        asyncio.create_task(
            mcp_state.put(key, {"url": mcp_url, "registered_by": component_name})
        )
        logger.info(
            "Phase 0: registered %s endpoint to MCP: %s -> %s",
            component_name,
            key,
            mcp_url,
        )
    except RuntimeError:
        # No running event loop — sync fallback using client directly
        import httpx2 as httpx
        from mcp_common.exceptions import MCPServerError

        from .mcp_bridge import MCPClient

        client = MCPClient(base_url=mcp_state._client._base_url, internal=True)  # ty: ignore[missing-attribute]
        try:
            asyncio.run(
                client.put(key, {"url": mcp_url, "registered_by": component_name})
            )
            logger.info(
                "Phase 0: registered %s endpoint to MCP (sync): %s -> %s",
                component_name,
                key,
                mcp_url,
            )
        except (
            MCPServerError,
            httpx.HTTPError,
            OSError,
            RuntimeError,
            ValueError,
        ) as exc:
            # MCP registration failures are non-fatal
            logger.warning(
                "Phase 0: failed to register %s endpoint to MCP: %s",
                component_name,
                exc,
            )


def _import_adapter_class(name: str) -> type | None:
    try:
        if name == "prefect":
            from ..adapters.orchestration.prefect import PrefectAdapter

            return PrefectAdapter
        if name == "llamaindex":
            from ..engines.llamaindex import LlamaIndexAdapter

            return LlamaIndexAdapter
        if name == "agno":
            from ..adapters.orchestration.agno import AgnoAdapter

            return AgnoAdapter
        if name == "hatchet":
            from ..engines.hatchet import HatchetAdapterImpl

            return HatchetAdapterImpl
        if name == "pydantic_ai":
            from ..agents.pydantic_ai import PydanticAIAdapter

            return PydanticAIAdapter
        if name == "worker":
            from ..adapters.orchestration.worker import WorkerOrchestratorAdapter

            return WorkerOrchestratorAdapter
    except ImportError:
        return None
    return None


def _collect_adapter_classes(app: Any, logger: Any) -> dict[str, type]:
    adapter_specs = [
        ("prefect", app.config.adapters.prefect_enabled),
        ("llamaindex", app.config.adapters.llamaindex_enabled),
        ("agno", app.config.adapters.agno_enabled),
        ("hatchet", app.config.adapters.hatchet_enabled),
        ("pydantic_ai", app.config.adapters.pydantic_ai_enabled),
        ("worker", getattr(app.config.workers, "enabled", True)),
    ]
    adapter_classes: dict[str, type] = {}
    for name, enabled in adapter_specs:
        if not enabled:
            continue
        cls = _import_adapter_class(name)
        if cls is not None:
            adapter_classes[name] = cls
        else:
            logger.warning("%s adapter not available due to missing dependencies", name)
    return adapter_classes


def _instantiate_adapters(
    app: Any, adapter_classes: dict[str, type], logger: Any
) -> None:
    for adapter_name, adapter_class in adapter_classes.items():
        try:
            if adapter_name == "hatchet":
                config_arg = app.config.hatchet
            elif adapter_name == "pydantic_ai":
                from ..agents.pydantic_ai import (
                    PydanticAISettings,
                    default_primary_model_config,
                )

                config_arg = PydanticAISettings(
                    primary_model=default_primary_model_config()
                )
            else:
                config_arg = app.config
            app.adapters[adapter_name] = adapter_class(config_arg)
        except ImportError as exc:
            logger.warning(
                "%s adapter initialization skipped due to missing optional dependencies: %s",
                adapter_name,
                exc,
            )
        except Exception as exc:  # bootstrap init — broad catch wraps adapter init failure into ConfigurationError
            raise ConfigurationError(
                message=f"Failed to initialize {adapter_name} adapter: {exc}",
                details={
                    "adapter": adapter_name,
                    "error": str(exc),
                    "error_type": type(exc).__name__,
                },
            ) from exc


def initialize_adapters(app: Any) -> None:
    """Initialize enabled adapters based on configuration."""

    logger = logging.getLogger(__name__)
    adapter_classes = _collect_adapter_classes(app, logger)
    _instantiate_adapters(app, adapter_classes, logger)

    worker_adapter = app.adapters.get("worker")
    app._worker_manager = (
        getattr(worker_adapter, "worker_manager", None)
        if worker_adapter is not None
        else None
    )


def init_observability(app: Any):
    """Initialize the shared observability service.

    CAL-2 (round-2 review): also wires the change-point detector
    tick loop so the Phase 6 pipeline has a production caller.
    The tick loop runs at the configured cadence (default 60s)
    and feeds ``_evaluate_change_point(target_metric, value)`` per
    tick. Without this the detector wiring existed only in tests.

    Phase 4 (settle-semantic-merge plan): runs the mergiraf startup
    guard BEFORE the observability manager is constructed. Loud-
    failure semantics per R3 #2 Critical: operator sees the failure
    at process start, NOT deferred to first apply.
    """
    # Phase 4: install the Oneiric settings into the merge module's
    # runtime config and run the startup guard. This MUST run before
    # the observability manager is constructed — the guard raises
    # ``MergeDriverUnavailableError`` to halt boot when the operator
    # configured ``merge_driver_required=True`` but ``mergiraf`` is
    # missing. The runtime config drives the default-resolution matrix
    # in ``mahavishnu.settle.merge._resolve_default_strategy``.
    _install_merge_driver_runtime_config(app)

    from .observability import init_observability as _init_observability

    manager = _init_observability(app.config)
    # R3-C1 (round-3 review): the tick loop cannot start here
    # because ``__init__`` is sync — ``asyncio.get_running_loop()``
    # raises ``RuntimeError``. Operators must call the manager's
    # ``start_change_point_tick_loop`` from an async startup path
    # (e.g. ``MahavishnuApp.start_change_point_tick_loop``). When
    # not started, the §7 stage-1 gate is vacuously zero; the runbook
    # escalation policy explicitly assumes the loop is running. Log
    # loudly so operators see the gap.
    #
    # 2026-10-24: this used to *opportunistically* start the loop when
    # it noticed a running loop — and every call site invoked the
    # (then-``async def``) manager method WITHOUT ``await``, so
    # ``app._change_point_tick_task`` held a coroutine, not a task. The
    # loop never ran, the coroutine was collected unawaited (a
    # RuntimeWarning on every CLI run), and the stop path called
    # ``coroutine.cancel()``, which does not exist.
    #
    # It no longer starts the loop at all. ``__init__`` has no matching
    # teardown, so a task started here would be orphaned whenever the
    # event loop closed — a "Task was destroyed but it is pending!"
    # warning at best, a leaked task at worst. The MCP server's
    # lifespan is the async lifecycle that starts it AND stops it
    # (``mahavishnu/mcp/lifecycle.py``). Short-lived CLI commands never
    # need a 60s-cadence drift detector.
    app._change_point_tick_task = None
    from oneiric.core.logging import get_logger

    logger = get_logger(__name__)
    logger.info(
        "change-point detector tick loop not started by init_observability; "
        "it is started and stopped by the MCP server lifespan "
        "(MahavishnuApp.start_change_point_tick_loop). Until then, "
        "drift_detected_total stays at zero."
    )
    return manager


# req: REQ-SM-005
def _install_merge_driver_runtime_config(app: Any) -> None:
    """Install the merge driver config and run the startup guard.

    Phase 4 (settle-semantic-merge plan REQ-SM-005, R3 #2 Critical):
    when ``merge_driver_required=True`` and the mergiraf binary is
    missing, refuse to boot. The default-resolution matrix in
    :func:`mahavishnu.settle.merge._resolve_default_strategy` reads
    these settings on every call.

    Loud-failure semantics: the guard raises
    :class:`mahavishnu.settle.merge.MergeDriverUnavailableError` at
    process start. Operators see the failure in the boot log, NOT
    on the first ``mahavishnu_worker_settle`` action — that would crash mid-
    workflow and leave the audit trail half-written.

    Phase 4 deferred review (M4): registers the
    ``mark_merge_driver_fallback`` callback so the settle module no
    longer needs to import from ``mahavishnu.core.health``. The
    dependency direction is now settle ← core (bootstrap wires it)
    rather than settle → core.health (the prior inversion).

    Round-4 review (C2): the guard fires whenever ``cfg_required=True``
    regardless of ``cfg_default``. An operator on the Phase 4 default
    ``"line"`` who flips ``merge_driver_required=True`` (e.g. to opt
    into a future default) would otherwise get zero boot-time protection
    against a missing mergiraf. The runtime fallback path (Phase 4 R3
    #3 mitigation) is unaffected: it still falls back to LINE when
    ``required=False``.
    """
    from mahavishnu.settle.merge import (
        MergeDriverUnavailableError,
        register_mark_fallback_callback,
        set_merge_driver_runtime_config,
    )

    cfg = getattr(app, "config", None)
    if cfg is None:
        return  # No config yet — bootstrap hasn't reached load_config.

    cfg_default = getattr(cfg, "merge_driver_default", "line")
    cfg_required = getattr(cfg, "merge_driver_required", False)

    # Phase 4 deferred review (M3): capture the returned snapshot so
    # callers/tests can compare against expectations. The frozen
    # contract means the module global is also replaced atomically.
    set_merge_driver_runtime_config(default=cfg_default, required=cfg_required)

    # Phase 4 deferred review (M4): wire the health-module timestamp
    # callback. The settle module imports nothing from core.health;
    # instead the bootstrap owns the wiring. Tests can install their
    # own callback via ``register_mark_fallback_callback`` later.
    from .health import mark_merge_driver_fallback

    register_mark_fallback_callback(mark_merge_driver_fallback)

    # Startup guard: hard-fail at boot when mergiraf is required but
    # missing. We deliberately do NOT defer this check to ``merge_three_way``
    # because that would mean the app boots green and crashes on first
    # apply — operator-trust erosion per R3 #2 Critical.
    #
    # Round-4 review fix (C2): the guard fires whenever ``cfg_required=True``
    # — the prior conjunction with ``cfg_default == "mergiraf"`` left an
    # operator on the default ``"line"`` flag with no boot-time protection.
    # Probe the binary now (populates the process-lifetime cache).
    if cfg_required:
        from mahavishnu.settle.merge import _resolve_mergiraf_binary

        binary = _resolve_mergiraf_binary()
        if binary is None:
            raise MergeDriverUnavailableError(
                f"merge_driver_required=True but mergiraf binary not found "
                f"on $PATH (merge_driver_default={cfg_default!r}). The app "
                f"refuses to boot because loud-failure at process start is "
                f"preferred over deferred crash on first apply (R3 #2 "
                f"Critical). Install mergiraf (brew install mergiraf bundles "
                f"tree-sitter grammars; cargo binstall mergiraf ships only "
                f"the binary) or set merge_driver_required=False."
            )


def init_health_endpoint(app: Any):
    """Initialize the optional health endpoint."""
    if not app.config.health.enabled:
        return None

    from .health import HealthEndpoint, ServiceInfo

    service_info = ServiceInfo(
        name="mahavishnu",
        version=getattr(app.config, "version", "0.3.2"),
    )
    return HealthEndpoint(
        service_info=service_info,
        config=app.config.health,
    )


def initialize_runtime_services(app: Any) -> None:
    """Initialize the remaining runtime services on the application.

    Composition: this dispatcher stays flat (C901) because each
    failure-isolated or config-gated subsystem has its own helper below.
    Order of calls matches the original initialization sequence so any
    cross-dependencies (e.g. ``ApprovalManager`` reading ``app._mcp_state``)
    remain satisfied.
    """
    from collections import deque

    from ..qc.checker import QualityControl
    from ..session.checkpoint import SessionBuddy
    from .approval_manager import ApprovalManager
    from .monitoring import MonitoringService
    from .opensearch_integration import OpenSearchIntegration
    from .permissions import RBACManager
    from .resilience import ErrorRecoveryManager, ResiliencePatterns
    from .skill_registry import SkillRegistry
    from .workflow.state import StateManager

    app.qc = QualityControl(app.config)
    app.session_buddy = SessionBuddy(app.config)
    app.session_buddy_integration = app.session_buddy

    app.coordination_memory = _init_coordination_memory(app)
    app.repository_messenger = _init_repository_messenger(app)

    app.terminal_manager = None
    if app.config.terminal.enabled:
        app.terminal_manager = app._init_terminal_manager()

    app.workflow_state_manager = StateManager()
    app.skill_registry = SkillRegistry()
    app.event_activity = deque(maxlen=200)
    app.fix_activity = deque(maxlen=200)

    app.pool_manager = None
    app.memory_aggregator = None
    if app.config.pools.enabled:
        try:
            app.pool_manager = app._init_pool_manager()
        except ImportError as exc:
            # Belt-and-suspenders per Plan v3 Phase 1m (Agent 2 finding A): if a future
            # refactor moves pool imports outside the inner try/except, this outer
            # guard keeps App.__init__ from crashing on optional-dep absence (e.g.
            # ``runpod_pool`` with the ``gpu`` extra not installed).
            logger.warning(
                "Pool manager required import missing at App init (%s); pool subsystem disabled",
                getattr(exc, "name", None) or exc,
            )
            app.pool_manager = None
        if app.config.pools.memory_aggregation_enabled:
            try:
                app.memory_aggregator = app._init_memory_aggregator()
            except ImportError as exc:
                logger.warning(
                    "Memory aggregator required import missing at App init (%s); memory subsystem disabled",
                    getattr(exc, "name", None) or exc,
                )
                app.memory_aggregator = None

    app._learning_pipeline = None
    if app.config.learning.enabled:
        app._learning_pipeline = app._init_learning_pipeline()

    app.rbac_manager = RBACManager(app.config)
    _register_internal_service_user(app.rbac_manager)
    _register_plan_reader_user(app.rbac_manager)
    _register_declared_principals(app.rbac_manager)
    app.opensearch_integration = OpenSearchIntegration(app.config)

    app._mcp_state = _init_mcp_state(app)
    app.approval_manager = ApprovalManager(mcp_state=app._mcp_state)
    app.heal_record_store = HealRecordStore(HEAL_RECORD_STATE_PATH)
    app.resilience_manager = ResiliencePatterns(app)
    app.error_recovery_manager = ErrorRecoveryManager(app)
    app._resilience_monitoring_task = None
    app.monitoring_service = MonitoringService(app)

    app.dlq = None
    app.dlq_integration = None
    if getattr(app.config, "dlq", None) is not None:
        try:
            from .dlq_integration import create_dlq_integration

            app.dlq_integration = create_dlq_integration(app)
        except AttributeError, ImportError, TypeError, ValueError:
            logger.exception(
                "Failed to initialize DLQ integration; healing will skip "
                "dead-letter tasks"
            )

    app.routing_metrics_server = _init_routing_metrics(app)

    _init_backup_recovery(app)
    _init_worktree_coordinator(app)

    app.session_buddy_poller = None
    if app.config.session_buddy_polling.enabled:
        app.session_buddy_poller = _init_session_buddy_poller(app)


def _init_coordination_memory(app: Any) -> Any:
    """Build the cross-system coordination memory; ``None`` on failure."""
    from .coordination.memory import CoordinationMemory, SessionBuddyMemoryClient

    try:
        return CoordinationMemory(
            SessionBuddyMemoryClient(app.config.pools.session_buddy_url),
            akosha_url=app.config.pools.akosha_url,
        )
    except ValueError:  # invalid Session-Buddy/Akosha URL — app stays bootable
        return None


def _init_repository_messenger(app: Any) -> Any:
    """Build the inter-repo messenger; ``None`` on failure."""
    try:
        from ..messaging.repository_messenger import RepositoryMessenger

        return RepositoryMessenger(app)
    except ImportError:  # messenger module unavailable — app stays bootable
        return None


def _init_mcp_state(app: Any) -> Any:
    """Build the MCP state backend if both ``enabled`` and ``mcp_url`` are set."""
    from contextlib import suppress

    from .state_backends.mcp import MCPStateBackend, MCPStateConfig

    if not (app.config.mcp_state.enabled and app.mcp_url):
        return None
    with suppress(Exception):
        backend = MCPStateBackend(
            base_url=app.mcp_url,
            config=MCPStateConfig(
                enabled=app.config.mcp_state.enabled,
                flush_interval_seconds=app.config.mcp_state.flush_interval_seconds,
                max_routing_buffer_age_seconds=app.config.mcp_state.max_routing_buffer_age_seconds,
            ),
        )
        # Phase 0: register this component's MCP endpoint to MCP
        _register_component_endpoint(
            backend, "mahavishnu", app.config.tools.mcp_server_url
        )
        return backend
    return None


def _init_routing_metrics(app: Any) -> None:
    """Attach the routing-metrics exporter if the module and feature flag allow."""
    logger = logging.getLogger(__name__)
    try:
        from .routing_metrics import get_routing_metrics

        if getattr(app.config.monitoring, "routing_metrics_enabled", True):
            get_routing_metrics("mahavishnu")
            logger.info("Routing metrics registered on shared /metrics surface")
        else:
            logger.info("Routing metrics disabled by configuration")
    except ImportError:
        logger.warning(
            "Routing metrics module not available, skipping metrics initialization"
        )
    except (ValueError, RuntimeError) as exc:  # app runs without metrics
        logger.error("Failed to initialize routing metrics: %s", exc)


def _init_backup_recovery(app: Any) -> None:
    """Wire up the backup and disaster-recovery managers."""
    from .backup_recovery import BackupManager, DisasterRecoveryManager

    app.backup_manager = BackupManager(app)
    app.recovery_manager = DisasterRecoveryManager(app)


def _init_worktree_coordinator(app: Any) -> None:
    """Initialize the repo/worktree coordinator subsystem (best-effort)."""
    from .coordination.manager import CoordinationManager
    from .repo_manager import RepositoryManager

    logger = logging.getLogger(__name__)
    app.worktree_coordinator = None
    try:
        repos_path = validate_path(app.config.repos_path).expanduser()
        app.repository_manager = RepositoryManager(repos_path)
        app.coordination_manager = CoordinationManager(str(repos_path))
        logger.info("WorktreeCoordinator components initialized")
    except (
        ConfigurationError,
        OSError,
        ValidationError,
        ValueError,
    ) as exc:  # app runs without it
        logger.warning("Failed to initialize WorktreeCoordinator: %s", exc)


def _init_session_buddy_poller(app: Any) -> Any:
    """Build the Session-Buddy poller when polling is enabled."""
    from ..integrations.session_buddy_poller import SessionBuddyPoller

    logger = logging.getLogger(__name__)
    try:
        poller = SessionBuddyPoller(
            config=app.config,
            observability_manager=app.observability,
        )
        logger.info(
            "Session-Buddy poller initialized: endpoint=%s, interval=%ss",
            app.config.session_buddy_polling.endpoint,
            app.config.session_buddy_polling.interval_seconds,
        )
        return poller
    except (AttributeError, TypeError, ValueError) as exc:  # malformed polling config
        logger.warning("Failed to initialize Session-Buddy poller: %s", exc)
        return None


def set_app_context(app: Any) -> None:
    """Set application context for dependency injection."""
    from .context import set_app_context as set_context
    from .oneiric_client import set_mcp_client_base_url

    set_mcp_client_base_url(app.mcp_url)

    agno_adapter = app.adapters.get("agno")
    llm_factory = None
    if agno_adapter is not None:

        class DefaultLLMFactory:
            """Default LLM factory using Agno configuration."""

            def __init__(self, config):
                self._config = config

            def create_llm(
                self, provider: str | None = None, model_id: str | None = None, **kwargs
            ):
                # Try ``agno.llm.LLM`` first: it is the canonical seam the
                # bootstrap factory was wired against, and it is also the
                # only import path that remains compatible with test
                # monkey-patching (the test suite substitutes a stub
                # ``FakeLLM`` for ``agno.llm.LLM`` to verify wiring
                # without instantiating Agno's abstract ``Model``).
                try:
                    from agno.llm import (  # ty: ignore[import-not-found]  # noqa: N811 — upstream `LLM` is a class, not a constant; rename avoids name collision with the LLM constant
                        LLM as _AgnoModel,  # rename avoids name collision with the LLM constant
                    )
                except ImportError:
                    try:
                        from agno.models.base import (
                            Model as _AgnoModel,  # pyright: ignore[reportMissingImports]
                        )
                    except ImportError as exc:
                        raise ImportError(
                            "agno does not expose a usable Model/LLM class"
                        ) from exc

                actual_provider = provider or self._config.agno.llm.provider.value
                actual_model = model_id or self._config.agno.llm.model_id
                llm_kwargs: dict[str, Any] = {
                    "provider": actual_provider,
                    "model": actual_model,
                }
                # base_url is no longer provider-specific; AgnoLLMConfig.base_url is the
                # provider-aware endpoint, retained for back-compat with anthropic/openai/minimax.
                llm_kwargs["base_url"] = self._config.agno.llm.base_url
                llm_kwargs.update(kwargs)
                return _AgnoModel(**llm_kwargs)

            def get_default_provider(self) -> str:
                return self._config.agno.llm.provider.value

            def get_default_model(self) -> str:
                return self._config.agno.llm.model_id

        llm_factory = DefaultLLMFactory(app.config)

    set_context(llm_factory=llm_factory, agno_adapter=agno_adapter, app=app)  # ty: ignore[invalid-argument-type]

    logger = logging.getLogger(__name__)
    if llm_factory or agno_adapter:
        logger.info(
            "Application context initialized: llm_factory=%s, agno_adapter=%s",
            "available" if llm_factory else "not available",
            "available" if agno_adapter else "not available",
        )


def init_terminal_manager(app: Any) -> Any:
    """Initialize terminal manager with the current MCP client wiring.

    Previously this returned ``None`` unconditionally with a comment saying
    the manager would be built later in the MCP server context. That left
    every CLI code path (``mahavishnu pool ...``, ``mahavishnu shell``,
    ``mahavishnu agent ...``) with a ``terminal_manager = None`` and broke
    pool/worker execution when launched outside the MCP server. The real
    implementation lives in ``mahavishnu.mcp.bootstrap`` and now delegates
    here so both paths converge on the same code.
    """

    logger = logging.getLogger(__name__)
    try:
        # Local import to avoid a circular dependency between
        # ``mahavishnu.core.bootstrap`` and ``mahavishnu.mcp.bootstrap``
        # (``mcp.server_core`` imports this module to register tools,
        # so loading it eagerly would form a cycle).
        from ..mcp.bootstrap import init_terminal_manager as _mcp_init_terminal_manager

        return _mcp_init_terminal_manager(app)
    except ImportError as exc:  # the MCP init itself already degrades to ``None``
        logger.warning("Failed to initialize terminal manager: %s", exc)
        return None


# req: REQ-SUB-001
def resolve_mcp_url(config: Any) -> str:
    """Build the substrate MCP URL from config.

    Implements: REQ-SUB-001

    Resolution order: the ``health.dependencies.mcp`` override, then
    ``tools.mcp_server_url`` (mahavishnu's own MCP server), then
    :data:`~mahavishnu.core.mcp_bridge.DEFAULT_SUBSTRATE_MCP_URL`.

    The substrate is mahavishnu's **own** server: the KV and
    durable-state tools it speaks (``mahavishnu_kv_*``) are registered
    there. A previous default pointed at a decommissioned service's port
    — and that service's tool API (``put``, ``get``,
    ``query_time_series``) exists on no live server in the fleet.
    """
    dependency = config.health.dependencies.get("mcp")
    if dependency is not None:
        scheme = "https" if dependency.use_tls else "http"
        return f"{scheme}://{dependency.host}:{dependency.port}/mcp"

    tools = getattr(config, "tools", None)
    own_url = getattr(tools, "mcp_server_url", None)
    if own_url:
        return str(own_url).rstrip("/")

    return DEFAULT_SUBSTRATE_MCP_URL


def _register_internal_service_user(rbac_manager: Any) -> None:
    """Register the identity the in-process substrate client uses.

    Implements: REQ-SUB-004

    The KV tools are gated by ``require_mcp_auth``, which denies any
    call without a ``user_id``. The self-call carries no inbound
    Authorization header, so it names this principal explicitly. The
    principal carries the ``internal_service`` role — exactly the
    ecosystem-state permissions the KV tools gate on, and nothing more.
    It is created once and left in place across restarts.
    """
    from mahavishnu.core.mcp_bridge import INTERNAL_SERVICE_USER_ID

    if INTERNAL_SERVICE_USER_ID in getattr(rbac_manager, "users", {}):
        return
    try:
        rbac_manager.create_user_sync(
            INTERNAL_SERVICE_USER_ID, roles=["internal_service"]
        )
    except ValueError as exc:  # invalid principal — must not stop the app
        logger.warning("Could not register the internal service principal: %s", exc)


def _register_plan_reader_user(rbac_manager: Any) -> None:
    """Register the identity the fleet presents when it reads the plan index.

    The plan-index surfaces are gated on ``Permission.READ_PLAN_INDEX``,
    and the gate additionally demands the fleet credential
    (:mod:`mahavishnu.mcp.fleet_auth`). The principal itself is created
    here rather than through a tool call so that it exists after every
    restart: ``RBACManager`` keeps its users in memory, so a principal
    minted at runtime is gone when the process ends.

    The role carries exactly one permission. The credential is what makes
    the grant meaningful; the role is what makes it *narrow*.
    """
    from mahavishnu.mcp.fleet_auth import PLAN_READER_USER_ID

    if PLAN_READER_USER_ID in getattr(rbac_manager, "users", {}):
        return
    try:
        rbac_manager.create_user_sync(PLAN_READER_USER_ID, roles=["plan_reader"])
    except ValueError as exc:  # invalid principal — must not stop the app
        logger.warning("Could not register the plan reader principal: %s", exc)


def _register_declared_principals(rbac_manager: Any) -> None:
    """Register the principals declared in the principals file.

    The RBAC user store is in memory, so a principal only exists while
    the process does. A *declared* principal is registered on every
    boot, which is what makes it survive a restart — and it is how an
    operator provisions one, since user creation is no longer an MCP
    tool (see ``docs/decisions/2026-12-04-verified-identity-channel.md``).

    A malformed file is a warning, not a failure: the server still
    starts, and the operator sees what is wrong.

    Args:
        rbac_manager: The manager to register the principals with.
    """
    from mahavishnu.core.principals import read_principals

    try:
        principals = read_principals()
    except (ConfigurationError, OSError, ValueError) as exc:
        # A bad file (including a non-UTF-8 one) must not stop the app.
        logger.warning("Could not read the declared principals: %s", exc)
        return

    known_roles = getattr(rbac_manager, "roles", {})
    for principal in principals:
        unknown = [role for role in principal.roles if role not in known_roles]
        if unknown:
            logger.warning(
                "Skipping declared principal %s: unknown role(s) %s",
                principal.user_id,
                ", ".join(unknown),
            )
            continue
        try:
            rbac_manager.create_user_sync(
                principal.user_id,
                roles=principal.roles,
                allowed_repos=principal.allowed_repos,
            )
            logger.info(
                "Registered declared principal %s with role(s) %s",
                principal.user_id,
                ", ".join(principal.roles),
            )
        except ValueError as exc:  # invalid principal — must not stop the app
            logger.warning(
                "Could not register the declared principal %s: %s",
                principal.user_id,
                exc,
            )


def init_pool_manager(app: Any) -> Any:
    """Initialize pool manager with the configured routing and persistence."""

    logger = logging.getLogger(__name__)
    try:
        from ..mcp.protocols.message_bus import MessageBus
        from ..pools.manager import PoolManager, PoolSelector

        message_bus = MessageBus()
        pool_manager = PoolManager(
            terminal_manager=app.terminal_manager,
            session_buddy_client=app.session_buddy,
            message_bus=message_bus,
            mcp_state=getattr(app, "_mcp_state", None),
            caller_quota=getattr(app.config, "caller_quota", None),
            workflow_state_manager=getattr(app, "workflow_state_manager", None),
        )
        selector = PoolSelector(app.config.pools.routing_strategy)
        pool_manager.set_pool_selector(selector)
        logger.info(
            "Pool manager initialized (strategy=%s, default_type=%s)",
            app.config.pools.routing_strategy,
            app.config.pools.default_type,
        )
        return pool_manager
    except (ImportError, ModuleNotFoundError) as exc:
        # Recoverable: optional-dep missing (e.g. ``runpod_pool`` with the ``gpu``
        # extra not installed) or system binary missing on PATH. Pool subsystem
        # is disabled but the rest of the app boots. Per Plan v3 Phase 1m.
        logger.warning(
            "Pool manager required import missing (%s); pool subsystem disabled",
            getattr(exc, "name", None) or exc,
        )
        return None
    except Exception:  # bootstrap init — broad catch surfaces hard pool init errors via logger.exception then re-raises
        # Hard error — TypeError, RuntimeError, ValueError, etc. These are real
        # bugs (bad config, ACL misconfig, message bus init failure). Surface via
        # full traceback so an operator sees the real failure instead of a silent
        # None. Per Plan v3 Phase 1m.
        logger.exception(
            "Pool manager hard failure — see traceback; this is a real bug"
        )
        raise


def init_memory_aggregator(app: Any) -> Any:
    """Initialize memory aggregator for cross-pool memory sync."""

    logger = logging.getLogger(__name__)
    try:
        from ..pools.memory_aggregator import MemoryAggregator

        memory_aggregator = MemoryAggregator(
            session_buddy_url=app.config.pools.session_buddy_url,
            sync_interval=app.config.pools.memory_sync_interval,
        )
        logger.info(
            "Memory aggregator initialized (sync_interval=%ss)",
            app.config.pools.memory_sync_interval,
        )
        return memory_aggregator
    except (ImportError, ValueError) as exc:  # app runs without the aggregator
        logger.warning("Failed to initialize memory aggregator: %s", exc)
        return None


def init_learning_pipeline(app: Any) -> Any:
    """Initialize the review-gated learning pipeline service."""

    logger = logging.getLogger(__name__)
    try:
        from .learning_pipeline import LearningPipelineService

        pipeline = LearningPipelineService(
            config=app.config.learning,
            session_buddy_url=app.config.pools.session_buddy_url,
            akosha_url=app.config.pools.akosha_url,
        )
        logger.info(
            "Learning pipeline initialized (interval=%ss, max_evidence=%s)",
            app.config.learning.collection_interval_seconds,
            app.config.learning.max_evidence_per_cycle,
        )
        return pipeline
    except ImportError as exc:  # learning pipeline unavailable — app keeps running
        logger.warning("Failed to initialize learning pipeline: %s", exc)
        return None


async def recover_workflow_state_from_mcp(app: Any) -> None:
    """Restore in-flight workflow state from MCP on startup."""
    if app._mcp_state is None:
        return

    logger = logging.getLogger(__name__)
    try:
        entries = await app._mcp_state.recover_workflows()
        recovered = 0
        for value in entries:
            if isinstance(value, dict) and value.get("status") == "running":
                workflow_id = value.get("execution_id", "unknown")
                app.active_workflows.add(workflow_id)
                recovered += 1
        if recovered:
            logger.info("Recovered %d in-flight workflows from MCP", recovered)
    except (OSError, RuntimeError, ValueError) as exc:  # no workflows to recover
        logger.debug("MCP workflow recovery skipped: %s", exc)


async def recover_approvals_from_mcp(app: Any) -> None:
    """Restore pending approvals from MCP on startup."""
    if app._mcp_state is None:
        return

    logger = logging.getLogger(__name__)
    try:
        entries = await app._mcp_state.list_prefix("approval/v1/")
        restored = app.approval_manager.restore_from_mcp_entries(entries)
        if restored:
            logger.info("Recovered %d pending approvals from MCP", restored)
    except (OSError, RuntimeError, ValueError) as exc:  # no approvals to recover
        logger.debug("MCP approval recovery skipped: %s", exc)
