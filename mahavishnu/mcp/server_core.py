"""FastMCP server implementation for Mahavishnu."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import UTC, datetime
from functools import wraps
from importlib.metadata import PackageNotFoundError, version
import inspect
from logging import getLogger
import time
from typing import Any, cast
import uuid

from mcp_common.fastmcp import FastMCP
from mcp_common.server.telemetry import FastMCPOpenTelemetryMiddleware
from mcp_common.tools.dispatch import _apply_tool_profile

from monitoring.metrics import (
    mcp_tool_calls_total,
    mcp_tool_duration_seconds,
    mcp_tools_registered,
)

from ..core.app import MahavishnuApp
from ..core.auth import get_auth_from_config
from ..core.errors import ConfigurationError
from ..core.metrics_schema import TaskType
from ..core.permissions import Permission
from ..core.task_envelope import (
    ADAPTER_TASK_TYPES,
    TaskControlParams,
    TaskEnvelope,
    TaskParams,
)
from ..core.workflow.pool_dispatch import read_pool_dispatch_record
from .bootstrap import init_terminal_manager as _init_terminal_manager_helper
from .bootstrap import register_health_endpoint as _register_health_endpoint_helper
from .error_envelope import wrap_error
from .identity import MODE_CLAIMED, build_credential_bindings
from .lifecycle import register_worktree_tools as _register_worktree_tools_helper
from .lifecycle import start_server as _start_server_helper
from .lifecycle import stop_server as _stop_server_helper
from .middleware.auth_context import AuthContextMiddleware
from .tools.profiles import (
    MAHAVISHNU_MANDATORY_GROUPS,
    PROFILE_REGISTRATIONS,
    REGISTRATION_MAP,
    settings_yaml_loader,
)

logger = getLogger(__name__)

# Get version from package metadata
try:
    __version__ = version("mahavishnu")
except PackageNotFoundError:  # Package metadata absent (running from a checkout)
    __version__ = "0.0.0-unknown"


def _unwrap_call_tool_result(call_result: Any) -> Any:
    """Unwrap a FastMCP ``CallToolResult`` envelope to its payload.

    FastMCP wraps cross-process tool returns as
    ``CallToolResult(content=[TextContent(text=...)])``. For tools
    declared with ``-> dict[str, Any]`` (structured output) FastMCP also
    sets ``structured_content`` to the dict directly.

    Mirrors the shape of ``pools.session_buddy_pool._extract_tool_payload``
    (kept local here to avoid coupling ``mcp/`` to ``pools/``). Returns
    the dict directly for dict returns, the JSON-parsed payload for
    JSON-stringified returns, or the raw ``call_result`` unchanged when
    the shape is neither.
    """
    import json

    structured = getattr(call_result, "structured_content", None)
    if isinstance(structured, dict) and structured:
        return structured
    content = getattr(call_result, "content", None)
    if content and len(content) > 0:
        text = getattr(content[0], "text", None)
        if isinstance(text, str):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, (dict, list)):
                    return parsed
            except ValueError, TypeError:
                pass
            return text
    return call_result


# The legacy v1 status mapping (``_STATUS_TO_LEGACY``) is gone: the
# health body now carries the canonical mcp-common ``StatusValue``
# vocabulary directly, and ``core.health_aggregator`` owns the single
# mapping for every surface.


#: Fields flattened from the workflow execution envelope into the
#: ``trigger_workflow`` / ``get_workflow_status`` responses.
_ENVELOPE_RESPONSE_FIELDS: tuple[str, ...] = (
    "execution_id",
    "session_id",
    "adapter",
    "terminal_state",
    "exit_code",
    "stdout",
    "stderr",
    "output",
    "payload",
    "error",
    "cost",
    "permission_mode",
    "permission_mode_opt_in",
    "input_derived",
)


def _envelope_response_fields(
    result: dict[str, Any], *, workflow_id: str, adapter: str
) -> dict[str, Any]:
    """Flatten the execution envelope fields of ``result`` to the top level.

    The envelope sits at the top level of the tool return; it is never
    duplicated under a nested ``result`` key (Phase 4 task 6).
    """
    from ..core.status import TERMINAL_STATE_ALIASES
    from ..core.workflow_execution import _workflow_session_id

    status = result.get("status", "unknown")
    terminal_state = result.get("terminal_state")
    if terminal_state is None and isinstance(status, str):
        state = TERMINAL_STATE_ALIASES.get(status.strip().lower())
        if state is not None:
            terminal_state = state.value
    return {
        "execution_id": result.get("execution_id", workflow_id),
        "session_id": result.get("session_id") or _workflow_session_id(workflow_id),
        "adapter": result.get("adapter", adapter),
        "terminal_state": terminal_state,
        "exit_code": result.get("exit_code"),
        "stdout": result.get("stdout"),
        "stderr": result.get("stderr"),
        "output": result.get("output"),
        "payload": result.get("payload", {}),
        "error": result.get("error"),
        "cost": result.get("cost"),
        "permission_mode": result.get("permission_mode"),
        "permission_mode_opt_in": result.get("permission_mode_opt_in", False),
        "input_derived": result.get("input_derived", False),
    }


class FastMCPServer:
    """FastMCP server implementation for Mahavishnu."""

    def __init__(self, app=None, config=None):
        """Initialize the FastMCP server.

        Args:
            app: Optional MahavishnuApp instance (creates new one if None)
            config: Optional configuration object (used if app is None)
        """
        # Create the FastMCP server + register /health BEFORE creating
        # ``self.app`` — the latter blocks on heavy adapter init
        # (OpenSearch, LlamaIndex, Agno, session-buddy poller, ...).
        # ``/health`` only reads ``version`` (closure) and ``self.server``;
        # it never touches ``self.app``, so attaching it here means Uvicorn
        # can serve ``/health`` the instant it binds, regardless of how
        # long ``MahavishnuApp.__init__`` takes. This unblocks the launchd
        # ``launch_with_healthcheck.sh`` wrapper's 60s timeout. See
        # docs/plans/2026-08-20-mahavishnu-lifespan-health-bypass.md.
        self.server = FastMCP(name="Mahavishnu Orchestrator", version=__version__)
        _register_health_endpoint_helper(self, __version__)
        # Back-reference so the W0 helper's REGISTRATION_MAP functions can
        # recover the FastMCPServer wrapper (for app, terminal_manager, etc.)
        # from the FastMCP it receives. The W0 helper signature only
        # forwards the FastMCP, but our per-group functions need the wrapper.
        self.server._mhv_server = self  # ty: ignore[missing-attribute]

        if app is None:
            self.app = MahavishnuApp(config)
        else:
            self.app = app
        self.auth_handler = get_auth_from_config(self.app.config)
        # Phase 1.1 (B2 refuter-review fix): record the server
        # startup time so ``get_health`` can report ``uptime_seconds``
        # without re-deriving it. The HTTP ``/health`` route uses the
        # same canonical aggregator (see
        # ``mahavishnu.core.health_aggregator.aggregate_mahavishnu_health``)
        # so MCP and HTTP surfaces agree by construction.
        self._startup_time = datetime.now(UTC)
        self._registered_tool_count = 0
        self._heal_task: asyncio.Task[None] | None = None
        self._instrument_server_tool_registration()
        # 2026-09-28 trace-pipeline Phase 1.5 fix: register the enrichment
        # middleware FIRST (so it's INNER) and the upstream telemetry
        # middleware SECOND (so it's OUTER). FastMCP applies middlewares
        # in reverse registration order — registration order [enrich,
        # upstream] means call order [upstream, enrich, tool] and the
        # enrichment's finally block runs BEFORE the upstream's span
        # ends, so the task_class/selector/outcome attributes land on a
        # live span. Reversed from the original [upstream, enrich]
        # registration, which made enrichment outer and lost the attributes
        # on the already-ended upstream span.
        self._register_enrichment_middleware()
        self._register_telemetry_middleware()
        self._register_auth_context_middleware()

        # Initialize terminal manager if enabled
        #
        # ``init_terminal_manager`` reads ``server.config`` (see
        # ``mahavishnu/mcp/bootstrap.py``). This object is the
        # ``FastMCPServer`` wrapper, which does NOT expose ``.config`` —
        # it exposes ``.app.config``. Passing ``self`` therefore made the
        # helper log "server has no .config attribute" and return None,
        # so ``self.terminal_manager`` stayed None and the terminal group
        # was skipped at every profile tier.
        #
        # The ``MahavishnuApp`` already built a manager for itself during
        # ``initialize_runtime_services`` (``core/bootstrap.py``), which
        # passes the app — and the app DOES expose ``.config``. Reuse that
        # instance rather than constructing a second one: a second
        # TerminalManager would hold a second terminal-adapter with its
        # own session state, and the pool manager reads
        # ``app.terminal_manager`` (see below), so the two would diverge.
        self.terminal_manager = None
        if self.app.config.terminal.enabled:
            self.terminal_manager = getattr(self.app, "terminal_manager", None)
            if self.terminal_manager is None:
                # The app did not build one (terminal disabled at app
                # construction, or init failed). Fall back to building it
                # from the app, which exposes ``.config``.
                self.terminal_manager = _init_terminal_manager_helper(self.app)

            # Wire the terminal manager into the app slot that the
            # lifecycle's pool_manager bootstrap will read.
            # Phase 8 post-mortem (2026-10-12): the original code tried
            # ``self.app.pool_manager.terminal_manager = ...`` but at
            # ``FastMCPServer.__init__`` time the ``app.pool_manager``
            # slot is the class-annotation default (None) — the
            # ``MahavishnuApp._init_pool_manager`` helper is called
            # LATER from ``mahavishnu.mcp.lifecycle.start_server``
            # (line 248) and that helper reads
            # ``terminal_manager=app.terminal_manager`` directly. The
            # original line never matched because
            # ``app.pool_manager`` was the class-attribute default
            # value (None under the ``Any`` annotation) and never a
            # real ``PoolManager`` instance. The fix writes through
            # the slot the bootstrap actually reads.
            #
            # Note: the project's ``oneiric`` logger hierarchy is at
            # WARNING level at the root, so ``logger.info`` calls are
            # filtered out by default. We use ``logger.warning`` here
            # for visibility in production logs.
            if self.terminal_manager is not None:
                self.app.terminal_manager = self.terminal_manager
                logger.warning(
                    "Wired app.terminal_manager for downstream pool_manager init"
                )

        # Register HTTP health endpoint for Claude Code health checks
        # (already registered earlier in __init__ to bypass runtime init —
        # this call is a no-op kept for backward compatibility with callers
        # that invoke _register_health_endpoint manually).

        # Register all tools
        self._register_tools()
        self._update_registered_tool_metrics()

    def _register_telemetry_middleware(self) -> None:
        """Attach OpenTelemetry middleware when tracing is enabled."""
        observability = getattr(self.app.config, "observability", None)
        if observability is None or not getattr(
            observability, "tracing_enabled", False
        ):
            return

        service_name = getattr(self.app.config, "server_name", "mahavishnu")
        environment = "production"
        if hasattr(observability, "environment") and isinstance(
            observability.environment, str
        ):
            environment = observability.environment

        self.server.add_middleware(
            FastMCPOpenTelemetryMiddleware(
                service_name=service_name,
                environment=environment,
            )
        )
        logger.info(
            "Registered FastMCP OpenTelemetry middleware",
            extra={"service_name": service_name, "environment": environment},
        )

    def _register_enrichment_middleware(self) -> None:
        """Attach the tool-call span enrichment layer (REQ-TSQ-007).

        Gated independently of ``tracing_enabled`` — REQ-TSQ-007 mandates
        that ``tool_enrichment_enabled`` can be on even when OTel tracing
        is off. When tracing is off, the upstream telemetry middleware is
        not registered, so the active span is a no-op; enrichment still
        runs (it can still observe call latency for non-exported
        metrics), but its span writes are dropped. That matches the plan:
        a deliberate capability, not a footgun.

        Separated from ``_register_telemetry_middleware`` so the two
        gates are evaluated independently. Earlier revisions bundled
        the gates behind a single early-return, which made
        ``tool_enrichment_enabled`` structurally dependent on
        ``tracing_enabled`` — flagged by the security lens on 2026-09-27.
        """
        observability = getattr(self.app.config, "observability", None)
        if observability is None or not getattr(
            observability, "tool_enrichment_enabled", False
        ):
            return

        service_name = getattr(self.app.config, "server_name", "mahavishnu")
        environment = "production"
        if hasattr(observability, "environment") and isinstance(
            observability.environment, str
        ):
            environment = observability.environment

        from .tool_call_middleware import ToolCallEnrichmentMiddleware

        self.server.add_middleware(
            ToolCallEnrichmentMiddleware(
                service_name=service_name,
                environment=environment,
            )
        )
        logger.info(
            "Registered FastMCP ToolCallEnrichmentMiddleware",
            extra={"service_name": service_name, "environment": environment},
        )

    def _register_auth_context_middleware(self) -> None:
        """Attach the Bearer-token -> Context-state middleware.

        Task 11.9 — production callers authenticate via the request's
        ``Authorization`` header. The middleware extracts the user_id
        and stores it under the namespaced Context-state key
        ``"mahavishnu.user_id"``; the ``@require_mcp_auth`` decorator
        prefers that key over kwargs at gate time.

        The middleware also resolves the presented credential against
        the server-side credential registry and records the principal it
        names under ``"mahavishnu.verified_principal"`` — the identity
        the gate authorises when the identity mode is ``verified``.

        The mode is read from the server's own settings so the
        middleware and the gate cannot disagree about which channel is
        live. An unusable configuration stops the server here rather
        than at the first request.

        Raises:
            ConfigurationError: The settings name an unknown identity
                mode, or the mode is ``verified`` and no credential is
                bound to any principal an external caller could
                present.
        """
        settings = getattr(self.app, "config", None)
        middleware = AuthContextMiddleware(settings)
        self.server.add_middleware(middleware)
        logger.info(
            "Registered FastMCP AuthContextMiddleware",
            extra={"identity_mode": middleware.mode},
        )
        if middleware.mode == MODE_CLAIMED:
            logger.warning(
                "The MCP identity channel is in 'claimed' mode: the auth "
                "gate authorises the user_id the caller sent, so any client "
                "that can reach this server can name an existing principal "
                "and pass the RBAC lookup. Set MAHAVISHNU_IDENTITY__MODE=verified "
                "to authorise only a principal a bound credential names. See "
                "docs/decisions/2026-12-04-verified-identity-channel.md"
            )
            return

        # Verified mode. Every gated call now needs a credential, so a
        # deployment with nothing to verify against would answer
        # AUTH_IDENTITY_UNVERIFIED to everything and look healthy while
        # doing it. That is a misconfiguration, and the cheapest place
        # to say so is at startup.
        #
        # The internal self-call token is excluded from the count: it is
        # generated per process and only the in-process substrate client
        # can present it, so it cannot authenticate an external caller.
        external = [
            binding
            for binding in build_credential_bindings()
            if binding.source != "internal"
        ]
        if not external:
            raise ConfigurationError(
                message=(
                    "the MCP identity mode is 'verified' but no credential is "
                    "bound to a principal an external caller could present, so "
                    "every gated tool would be denied. Bind a credential to a "
                    "declared principal (see `mahavishnu user create "
                    "--credential-env-var`) or set MAHAVISHNU_IDENTITY__MODE=claimed"
                ),
                details={"identity_mode": middleware.mode},
            )
        logger.info(
            "The MCP identity channel is verified: %d credential(s) are bound "
            "to a principal an external caller can present",
            len(external),
        )

    def _instrument_server_tool_registration(self) -> None:
        """Wrap FastMCP tool registration so all tool handlers emit shared metrics."""
        original_tool = self.server.tool

        def instrumented_tool(*tool_args: Any, **tool_kwargs: Any):
            base_decorator = original_tool(*tool_args, **tool_kwargs)

            def decorator(func: Any) -> Any:
                wrapped = self._wrap_tool_handler(func)
                registered = base_decorator(wrapped)
                self._registered_tool_count += 1
                self._update_registered_tool_metrics()
                return registered

            return decorator

        self.server.tool = cast("Any", instrumented_tool)

    def _wrap_tool_handler(self, func: Any) -> Any:
        """Wrap a tool handler with Prometheus instrumentation."""

        @wraps(func)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            tool_name = func.__name__
            start_time = time.perf_counter()
            status = "success"

            try:
                result = await func(*args, **kwargs)
                status = self._classify_tool_result(result)
                return result
            except asyncio.CancelledError:
                status = "cancelled"
                raise
            except TimeoutError:
                status = "timeout"
                raise
            except (
                Exception
            ):  # MCP tool error handler — broad catch is the documented contract
                status = "error"
                raise
            finally:
                duration = time.perf_counter() - start_time
                mcp_tool_calls_total.labels(tool_name=tool_name, status=status).inc()
                mcp_tool_duration_seconds.labels(tool_name=tool_name).observe(duration)

        @wraps(func)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            tool_name = func.__name__
            start_time = time.perf_counter()
            status = "success"

            try:
                result = func(*args, **kwargs)
                status = self._classify_tool_result(result)
                return result
            except TimeoutError:
                status = "timeout"
                raise
            except (
                Exception
            ):  # MCP tool error handler — broad catch is the documented contract
                status = "error"
                raise
            finally:
                duration = time.perf_counter() - start_time
                mcp_tool_calls_total.labels(tool_name=tool_name, status=status).inc()
                mcp_tool_duration_seconds.labels(tool_name=tool_name).observe(duration)

        if inspect.iscoroutinefunction(func):
            async_wrapper.__wrapped__ = func
            async_wrapper.__annotations__ = dict(func.__annotations__)
            return async_wrapper
        sync_wrapper.__wrapped__ = func
        sync_wrapper.__annotations__ = dict(func.__annotations__)
        return sync_wrapper

    def _classify_tool_result(self, result: Any) -> str:
        """Map a tool result payload to a Prometheus status label."""
        if not isinstance(result, dict):
            return "success"

        status = result.get("status")
        error = result.get("error")
        if error:
            return "error"
        if isinstance(status, str) and status.lower() in {
            "error",
            "failed",
            "unhealthy",
        }:
            return "error"
        return "success"

    def _update_registered_tool_metrics(self) -> None:
        """Publish the current number of registered MCP tools."""
        server_name = getattr(self.app.config, "server_name", "mahavishnu")
        if not isinstance(server_name, str) or not server_name:
            server_name = "mahavishnu"
        mcp_tools_registered.labels(server=server_name).set(self._registered_tool_count)

    def _register_tools(self):
        """Register all MCP tools using the FastMCP decorator pattern.

        Structural C901 suppression: FastMCP's ``@server.tool()`` decorator
        requires each tool function to be defined inline so it can introspect
        the function name and signature for the MCP tool schema. Extracting
        each tool body to a separate method would either duplicate the
        signature (and break the schema) or lose FastMCP's introspection.
        The 27 tools registered here are intentionally kept inline; the
        complexity is the cost of the FastMCP API contract, not bad code.
        """
        # Register core tools using the server's tool decorator
        server = self.server

        @server.tool()
        async def mahavishnu_list_repos(
            tag: str | None = None,
            limit: int | None = None,
            offset: int | None = None,
            user_id: str | None = None,
        ) -> dict[str, Any]:
            """List repositories in the registry.

            Do NOT use to scan or read repository contents — this returns the
            catalog only. Use `mahavishnu_pool_route_execute` to dispatch work against a
            repo, or `mahavishnu_get_capability_result` to query a registered adapter.

            Returns a dict with keys `repos` (list of `{path, exists}`),
            `total_count`, `filtered_count`, and the `tag` filter that was
            applied. Empty `repos` is a valid output — the registry has no
            entries matching the filter (not an error).

            Fails with `status="error"` if the registry file is unreadable.

            Side effect: none.
            """
            try:
                repos = self.app.get_repos(tag=tag, user_id=user_id)

                # Apply pagination if specified
                if offset is not None:
                    repos = repos[offset:]
                if limit is not None:
                    repos = repos[:limit]

                return {
                    "repos": [{"path": repo, "exists": True} for repo in repos],
                    "total_count": len(self.app.get_repos(user_id=user_id)),
                    "filtered_count": len(repos),
                    "tag": tag,
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: registry read failures are returned as an error payload
                return {
                    "status": "error",
                    "error": f"Failed to list repositories: {e}",
                    "repos": [],
                    "total_count": 0,
                    "filtered_count": 0,
                }

        @server.tool()
        async def mahavishnu_trigger_workflow(
            adapter: str,
            task_type: str,
            params: dict[str, Any] | None = None,
            tag: str | None = None,
            repos: list[str] | None = None,
            timeout: int | None = None,
            user_id: str | None = None,
        ) -> dict[str, Any]:
            """Trigger a durable workflow execution through a registered
            adapter. Use for multi-step orchestrations that span repos or
            need durable state across hours or days.

            The adapter must be registered in the running server's
            `app.adapters`, which `core/bootstrap._collect_adapter_classes`
            builds from the resolved settings. The adapters that can be
            resolved today are `prefect`, `llamaindex`, `agno` and `worker`
            (when `workers.enabled` is true), plus `hatchet` only when
            `adapters.hatchet_enabled` is opt-in enabled, and `pydantic_ai`
            only when `adapters.pydantic_ai_enabled` is true and the
            optional `ai` dependency group is installed. Call
            `mahavishnu_list_adapters` for the runtime truth of which
            adapters this server registered and whether they are healthy.

            Each adapter runs its own kind of work: `prefect` is the
            durable flow engine, `llamaindex` runs RAG pipelines, `agno`
            runs agent loops, `worker` spawns one-shot agent CLIs
            (Claude Code, Pax), `hatchet` is an opt-in durable
            substrate, and `pydantic_ai` runs Pydantic AI agent calls
            with structured outputs. The adapter you name determines what
            the workflow runs.

            For ad-hoc single-task dispatch, prefer `mahavishnu_pool_route_execute` instead —
            it's lighter weight and goes through the pool manager. Use
            `mahavishnu_trigger_workflow` when you need durable orchestration, scheduled
            execution, or cross-adapter composition.

            **Adapter selection:**
            - `prefect` — durable flows with retries, scheduling, observability
              (best for production workflows)
            - `llamaindex` — RAG pipelines, document ingestion, semantic search
            - `agno` — agent loops, multi-step reasoning, tool use
            - `worker` — one-shot agent CLIs (Claude Code, Pax)
            - `hatchet` — opt-in durable event-driven engine, registered
              only when `adapters.hatchet_enabled` is true
            - `pydantic_ai` — Pydantic AI agents with structured outputs,
              registered only when `adapters.pydantic_ai_enabled` is true

            Returns a `workflow_id` immediately (C-NEW-5: fire-and-forget).
            Poll `mahavishnu_get_workflow_status(workflow_id=...)` for results.

            **Changed in 2.0.0** (the request contract is narrower; the
            workflow itself is not):

            - `params` is an *allowlisted* bag. The caller's dict no longer
              reaches the top level of the task an adapter reads — only the
              keys the adapters use (`query`, `index_id`, `top_k`,
              `file_types`, `exclude_patterns`, `id`, `focus`, `standards`,
              `target`, `scope`) and the `prompt` do. `output_type`,
              `system_prompt`, `tools` and `workflow_name` are dropped:
              they select the agent's behaviour, and a caller must not
              reach them.
            - `task_type` is capped at 100 characters.
            - A `target` must be repo-relative and free of `..` segments.
              An absolute path reaches any file the host can read.
            - `task_type` must be one the adapter implements. `llamaindex`
              implements `ingest`, `query` and `ingest_and_query`; asking
              it for anything else is an error, not a task it runs quietly
              some other way. `prefect`, `agno`, `worker` and `hatchet`
              have a default branch and accept any task type.
            - `adapter="worker"` now works, and spawns the agent CLIs
              directly.
            - `timeout` is the whole-execution deadline. It is not
              capped: a workflow that spans hours or days can say so. A
              negative value is refused. `0` means *unbounded*, the same
              as omitting the parameter — the deadline is only set when
              the caller named a positive one.

            **Changed in 3.0.0** (the execution envelope sits at the top
            level; the nested `result` key is gone):

            - `execution_id`, `session_id`, `adapter`, `terminal_state`,
              `exit_code`, `payload`, `error`, `cost`, `permission_mode`,
              `permission_mode_opt_in` and `input_derived` are returned
              at the top level.
            - `result` is removed, not deprecated: this plan is
              forward-only, so there is no translation shim and no
              compatibility window. A caller that read
              `result["workflow_id"]` reads `workflow_id` directly.
            - `terminal_state` and `status` report the same canonical
              terminal vocabulary as `mahavishnu_get_workflow_status` and
              `mahavishnu_workflow_get_outcome_tool`.

            Args:
                adapter: One of the registered adapters: `prefect`,
                    `llamaindex`, `agno`, `worker`, or opt-in `hatchet`
                    or `pydantic_ai`. Call `mahavishnu_list_adapters` for
                    what this server has registered.
                task_type: Workflow task type (e.g., `code_review`, `ingest`,
                    `deploy`). Adapter-specific.
                params: Optional workflow parameters. Allowlisted keys only.
                tag: Optional tag to filter target repos (from `ecosystem.yaml`).
                repos: Optional list of repo paths to scope the workflow to.
                timeout: Optional max seconds for the workflow to run.
                user_id: Optional user ID for quota / attribution.

            Returns:
                A workflow envelope at the top level: `workflow_id`,
                `status`, `execution_id`, `session_id`, `adapter`,
                `terminal_state`, `exit_code`, `payload`, `error`, `cost`,
                `permission_mode`, `permission_mode_opt_in`,
                `input_derived`, plus `repos_processed`, `successful_repos`,
                `failed_repos`, `execution_time` and `errors`. Runs
                synchronously within `timeout`; poll
                `mahavishnu_get_workflow_status` for a background workflow.

            Example:
                ```
                result = await mahavishnu_trigger_workflow(
                    adapter="prefect",
                    task_type="code_review",
                    repos=["/path/to/mahavishnu", "/path/to/akosha"],
                    params={"scope": "security"},
                )
                workflow_id = result["workflow_id"]
                ```
            """
            if params is None:
                params = {}
            try:
                # The caller's ``task_type`` names the adapter's
                # behaviour, and the adapter's vocabulary is its own. An
                # adapter with a default branch dispatches anything; one
                # with a closed vocabulary does not, so a task type it
                # does not own is a request for behaviour that does not
                # exist. It used to be answered with a per-repo "Unknown
                # task type" that the tool reported as a *completed*
                # workflow -- a silent no-op dressed as a success.
                vocabulary = ADAPTER_TASK_TYPES.get(adapter)
                if vocabulary is not None and task_type not in vocabulary:
                    raise ValueError(
                        f"adapter {adapter!r} does not implement task_type "
                        f"{task_type!r}; it implements "
                        f"{', '.join(sorted(vocabulary))}"
                    )

                # Determine repos to process
                if repos is not None:
                    target_repos = repos
                elif tag is not None:
                    target_repos = self.app.get_repos(tag=tag, user_id=user_id)
                else:
                    target_repos = self.app.get_repos(user_id=user_id)

                # Build the typed envelope.
                #
                # The caller's dict goes into ``params`` and is NOT
                # flattened into the top level: the control namespace is
                # server-owned, and a flattened bag would put caller
                # values exactly where the worker reads its substrate,
                # its worker count and its timeout.
                #
                # ``task_type`` keeps its current free-form meaning — it
                # is the operation, the adapter's behaviour selector. The
                # request contract still narrows, though: the tool is
                # 2.0.0, and the params allowlist, the 100-character
                # ``task_type`` cap, the repo-relative ``target`` rule and
                # the adapter's own task-type vocabulary are all new. The
                # docstring above lists them.
                #
                # req: REQ-C02
                envelope = TaskEnvelope(
                    routing_type=TaskType.AI_TASK,
                    id=f"wf_{uuid.uuid4().hex[:8]}_ai_task",
                    params=TaskParams.model_validate(
                        {**params, "operation": task_type}
                    ),
                    control=TaskControlParams(
                        deadline_seconds=timeout if timeout else None,
                        # The scope is the server's: the repo list the tool
                        # resolved and validated, never the caller's bag.
                        repos=list(target_repos),
                    ),
                )
                task = envelope.for_adapter(adapter)

                # Execute workflow with timeout if specified.
                #
                # The bound comes from the envelope, not from the raw
                # parameter: the envelope is the control plane's record
                # of what this execution is allowed to do, and a bound
                # the envelope documents but nothing reads is decorative.
                deadline = envelope.control.deadline_seconds
                if deadline is not None:
                    raw_result = await asyncio.wait_for(
                        self.app.execute_workflow_parallel(
                            task, adapter, target_repos, user_id=user_id
                        ),
                        timeout=deadline,
                    )
                else:
                    raw_result = await self.app.execute_workflow_parallel(
                        task, adapter, target_repos, user_id=user_id
                    )

                # FastMCP returns a CallToolResult envelope from cross-process
                # tool invocations (call_result.content[0].text is the
                # JSON-stringified payload, .structured_content is the dict
                # directly). The body below assumes a plain dict, so
                # unwrap via the same shape used in pools/session_buddy_pool
                # (see _extract_tool_payload there). Local copy to avoid
                # coupling mcp/ to pools/.
                result = _unwrap_call_tool_result(raw_result)
                if not isinstance(result, dict):
                    result = {}

                response = {
                    "workflow_id": result.get("workflow_id", "unknown"),
                    "status": result.get("status", "unknown"),
                    "repos_processed": result.get("repos_processed", 0),
                    "successful_repos": result.get("successful_repos", 0),
                    "failed_repos": result.get("failed_repos", 0),
                    "execution_time": result.get("execution_time_seconds"),
                    "errors": result.get("errors", []),
                }
                response.update(
                    _envelope_response_fields(
                        result,
                        workflow_id=response["workflow_id"],
                        adapter=adapter,
                    )
                )
                return response
            except TimeoutError:
                # Create a workflow ID for the timeout case. The suffix is
                # the BOUNDED routing type: the caller's operation is not
                # a safe key fragment, and the id is spliced into substrate
                # key paths.
                timeout_workflow_id = f"wf_timeout_{uuid.uuid4().hex[:8]}_ai_task"

                # Update workflow state to reflect timeout
                await self.app.workflow_state_manager.create(
                    workflow_id=timeout_workflow_id,
                    task=(
                        envelope.for_adapter(adapter)
                        if "envelope" in locals()
                        else {"type": task_type, "params": params}
                    ),
                    repos=target_repos,
                )
                timeout_envelope = _envelope_response_fields(
                    {
                        "status": "failed",
                        "terminal_state": "failed",
                        "payload": {"error": "Workflow timed out"},
                        "error": wrap_error(
                            "WORKFLOW_TIMEOUT",
                            "Workflow timed out",
                            retryable=True,
                        ).model_dump(),
                    },
                    workflow_id=timeout_workflow_id,
                    adapter=adapter,
                )
                await self.app.workflow_state_manager.update(
                    workflow_id=timeout_workflow_id,
                    status="failed",
                    terminal_state="failed",
                    envelope=timeout_envelope,
                    error="Workflow timed out",
                    completed_at=asyncio.get_event_loop().time(),
                )

                return {
                    "workflow_id": timeout_workflow_id,
                    "status": "failed",
                    "repos_processed": 0,
                    "successful_repos": 0,
                    "failed_repos": len(target_repos),
                    "execution_time": timeout,
                    "errors": [
                        {"error": "Operation timed out", "type": "TimeoutError"}
                    ],
                    **timeout_envelope,
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: dispatch failures are returned as an error payload
                # Create a workflow ID for the error case. The suffix is the
                # BOUNDED routing type, for the same reason as the timeout
                # branch's.
                error_workflow_id = f"wf_error_{uuid.uuid4().hex[:8]}_ai_task"

                # Update the workflow state to reflect error
                error_envelope = _envelope_response_fields(
                    {
                        "status": "failed",
                        "terminal_state": "failed",
                        "payload": {"error": str(e), "type": type(e).__name__},
                        "error": wrap_error(
                            "WORKFLOW_FAILED",
                            str(e),
                            details={"error_type": type(e).__name__},
                        ).model_dump(),
                    },
                    workflow_id=error_workflow_id,
                    adapter=adapter,
                )
                with suppress(Exception):
                    # If we can't update the workflow state, continue with the response
                    task_for_state = (
                        envelope.for_adapter(adapter)
                        if "envelope" in locals()
                        else {"type": task_type, "params": params}
                    )
                    await self.app.workflow_state_manager.create(
                        workflow_id=error_workflow_id,
                        task=task_for_state,
                        repos=target_repos if "target_repos" in locals() else [],
                    )
                    await self.app.workflow_state_manager.update(
                        workflow_id=error_workflow_id,
                        status="failed",
                        terminal_state="failed",
                        envelope=error_envelope,
                        error=str(e),
                        completed_at=asyncio.get_event_loop().time(),
                    )

                return {
                    "workflow_id": error_workflow_id,
                    "status": "failed",
                    "repos_processed": 0,
                    "successful_repos": 0,
                    "failed_repos": len(target_repos)
                    if "target_repos" in locals()
                    else 0,
                    "execution_time": 0,
                    "errors": [{"error": str(e), "type": type(e).__name__}],
                    **error_envelope,
                }

        @server.tool()
        async def mahavishnu_get_workflow_status(
            workflow_id: str, user_id: str | None = None
        ) -> dict[str, Any]:
            """Get status of a workflow execution.

            Reads the workflow state store first, then falls back to the
            pool lane's per-dispatch substrate record at
            ``pool-dispatch/v1/{workflow_id}/``. That fallback is what makes
            a pool dispatch's workflow id resolvable: its record is one
            dict insert (never a whole-document state rewrite). The id is
            validated before it is spliced into the substrate key.
            """
            try:
                workflow_state = await self.app.workflow_state_manager.get(workflow_id)

                if workflow_state is None:
                    workflow_state = await read_pool_dispatch_record(workflow_id)

                if workflow_state is None:
                    return {
                        "workflow_id": workflow_id,
                        "status": "not_found",
                        "error": f"Workflow {workflow_id} not found",
                        "timestamp": asyncio.get_event_loop().time(),
                    }

                # Check if user has permission to view workflow status
                if user_id:
                    # Check if user has permission to view workflow status
                    has_permission = await self.app.rbac_manager.check_permission(
                        user_id, "*", Permission.VIEW_WORKFLOW_STATUS
                    )
                    if not has_permission:
                        return {
                            "workflow_id": workflow_id,
                            "status": "forbidden",
                            "error": f"User {user_id} does not have permission to view workflow status",
                            "timestamp": asyncio.get_event_loop().time(),
                        }

                envelope_data = workflow_state.get("envelope")
                if not isinstance(envelope_data, dict):
                    envelope_data = None
                record_status = workflow_state.get("status", "unknown")
                status_value = record_status
                if envelope_data is not None and isinstance(
                    envelope_data.get("terminal_state"), str
                ):
                    status_value = envelope_data["terminal_state"]
                else:
                    from ..core.status import TERMINAL_STATE_ALIASES

                    if isinstance(record_status, str):
                        mapped = TERMINAL_STATE_ALIASES.get(
                            record_status.strip().lower()
                        )
                        if mapped is not None:
                            status_value = mapped.value

                response = {
                    "workflow_id": workflow_id,
                    "status": status_value,
                    "progress": workflow_state.get("progress", 0),
                    "repos_processed": len(workflow_state.get("repos", [])),
                    "task_type": workflow_state.get("task", {}).get("type", "unknown"),
                    "created_at": workflow_state.get("created_at"),
                    "updated_at": workflow_state.get("updated_at"),
                    "completed_at": workflow_state.get("completed_at"),
                    "results_count": len(workflow_state.get("results", [])),
                    "errors_count": len(workflow_state.get("errors", [])),
                    "execution_time": workflow_state.get("execution_time_seconds"),
                }
                if workflow_state.get("reason") is not None:
                    response["reason"] = workflow_state.get("reason")
                if workflow_state.get("pool_id") is not None:
                    response["pool_id"] = workflow_state.get("pool_id")
                if envelope_data is not None:
                    response["envelope"] = envelope_data
                    for field in _ENVELOPE_RESPONSE_FIELDS:
                        response[field] = envelope_data.get(field)
                    response["status"] = envelope_data.get(
                        "terminal_state", status_value
                    )
                return response
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: state lookup failures are returned as an error payload
                return {
                    "workflow_id": workflow_id,
                    "status": "error",
                    "error": str(e),
                    "timestamp": asyncio.get_event_loop().time(),
                }

        @server.tool()
        async def mahavishnu_list_workflows(
            status: str | None = None,
            limit: int = 10,
            offset: int = 0,
            user_id: str | None = None,
        ) -> dict[str, Any]:
            """List workflows matching optional status filter.

            Do NOT use to run a new workflow — use `mahavishnu_trigger_workflow` for that.
            Do NOT use for aggregate metrics — use `mahavishnu_get_workflow_statistics`
            for that.

            Returns a dict with `workflows`, `total_count`, and the `status`
            filter that was applied. Empty `workflows` is a valid output
            (no workflows match the filter).

            Fails with `status="error"` if the caller lacks the
            LIST_WORKFLOWS permission.

            Side effect: none.
            """
            try:
                from ..core.status import ExecutionLifecycle

                # Check if user has permission to list workflows
                if user_id:
                    has_permission = await self.app.rbac_manager.check_permission(
                        user_id,
                        "*",
                        Permission.LIST_WORKFLOWS,  # "*" represents any repo for this permission
                    )
                    if not has_permission:
                        return {
                            "status": "error",
                            "error": f"User {user_id} does not have permission to list workflows",
                            "workflows": [],
                            "total_count": 0,
                        }

                # Convert status string to enum if provided
                status_enum = None
                if status:
                    try:
                        status_enum = ExecutionLifecycle(status)
                    except ValueError:
                        return {
                            "status": "error",
                            "error": f"Invalid status: {status}. Valid statuses: {[s.value for s in ExecutionLifecycle]}",
                            "workflows": [],
                            "total_count": 0,
                        }

                # Get workflows from the state manager
                workflows = await self.app.workflow_state_manager.list_workflows(
                    status=status_enum, limit=limit
                )

                # Apply offset for pagination
                workflows = workflows[offset:]

                return {
                    "status": "success",
                    "workflows": workflows,
                    "total_count": len(workflows),
                    "returned_count": len(workflows),
                    "limit": limit,
                    "offset": offset,
                    "status_filter": status,
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: workflow list failures are returned as an error payload
                return {
                    "status": "error",
                    "error": f"Failed to list workflows: {e}",
                    "workflows": [],
                    "total_count": 0,
                }

        @server.tool()
        async def mahavishnu_cancel_workflow(
            workflow_id: str, user_id: str | None = None
        ) -> dict[str, Any]:
            """Cancel a running workflow."""
            try:
                # Check if user has permission to cancel workflows
                if user_id:
                    has_permission = await self.app.rbac_manager.check_permission(
                        user_id, "*", Permission.CANCEL_WORKFLOW
                    )
                    if not has_permission:
                        return {
                            "workflow_id": workflow_id,
                            "status": "forbidden",
                            "error": f"User {user_id} does not have permission to cancel workflows",
                        }

                from mahavishnu.core.workflow_execution import (
                    cancel_workflow as _cancel_workflow,
                )

                await _cancel_workflow(self.app, workflow_id)

                return {
                    "workflow_id": workflow_id,
                    "status": "cancelled",
                    "message": f"Workflow {workflow_id} has been cancelled",
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: cancel failures are returned as an error payload
                return {
                    "workflow_id": workflow_id,
                    "status": "error",
                    "error": f"Failed to cancel workflow: {e}",
                }

        # NOTE: user creation is deliberately NOT an MCP tool. It used to
        # be ``mahavishnu_create_user``, and it was a privilege-escalation
        # path: the tool carried no auth gate, and its only check sat
        # inside ``if user_id_caller:`` — a parameter that defaulted to
        # ``None``. A caller that omitted it reached
        # ``rbac_manager.create_user`` with any role it named, so any
        # client that could reach the server could mint itself an
        # ``admin`` principal and hold every permission in the system.
        #
        # The fix is to take the capability off the network surface
        # rather than to gate it: the server's identity channel is
        # still forgeable by name (see
        # ``docs/decisions/2026-12-04-verified-identity-channel.md``), so
        # any gate built on a caller-supplied name would be theatre. An
        # operator provisions a principal with the CLI instead —
        # ``mahavishnu user create`` — which runs in-process, where the
        # caller already holds full trust.

        @server.tool()
        async def mahavishnu_check_permission(
            user_id: str, repo: str, permission: str
        ) -> dict[str, Any]:
            """Check if a user has a specific permission for a repository."""
            try:
                # Convert string permission to enum
                try:
                    perm_enum = Permission(permission)
                except ValueError:
                    return {
                        "status": "error",
                        "error": f"Invalid permission: {permission}",
                        "valid_permissions": [p.value for p in Permission],
                        "has_permission": False,
                    }

                has_permission = await self.app.rbac_manager.check_permission(
                    user_id, repo, perm_enum
                )

                return {
                    "user_id": user_id,
                    "repo": repo,
                    "permission": permission,
                    "has_permission": has_permission,
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: permission check failures are returned as an error payload
                return {
                    "status": "error",
                    "error": f"Failed to check permission: {e}",
                    "has_permission": False,
                }

        @server.tool()
        async def mahavishnu_get_observability_metrics() -> dict[str, Any]:
            """Get the current observability snapshot.

            Do NOT use to query historical metrics or read log lines — use
            `mahavishnu_search_logs` for that. Do NOT use for the ecosystem health roll-up
            — use `mahavishnu_get_monitoring_dashboard` for that.

            Returns a dict with `performance_metrics`, `recent_logs_count`,
            and `recent_logs_preview` (last 10 log lines). Empty
            `recent_logs_preview` is a valid output (no logs in window).

            Fails with `status="error"` if the observability subsystem is not
            initialized.

            Side effect: none.
            """
            try:
                if not self.app.observability:
                    return {
                        "error": "Observability system not initialized",
                        "metrics": {},
                    }

                # Get performance metrics
                perf_metrics = self.app.observability.get_performance_metrics()

                # Get recent logs
                recent_logs = self.app.observability.get_logs(limit=50)

                return {
                    "status": "success",
                    "performance_metrics": perf_metrics,
                    "recent_logs_count": len(recent_logs),
                    "recent_logs_preview": [
                        {
                            "timestamp": log.timestamp.isoformat(),
                            "level": log.level.value,
                            "message": log.message,
                            "attributes": log.attributes,
                        }
                        for log in recent_logs[-10:]  # Last 10 logs
                    ],
                    "timestamp": datetime.now(UTC).isoformat(),
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: observability failures are returned as an error payload
                return {
                    "error": f"Failed to get observability metrics: {e}",
                    "metrics": {},
                }

        @server.tool()
        async def mahavishnu_search_logs(
            query: str | None = None,
            level: str | None = None,
            workflow_id: str | None = None,
            repo_path: str | None = None,
            start_time: str | None = None,
            end_time: str | None = None,
            size: int = 100,
        ) -> dict[str, Any]:
            """Search logs with various filters."""
            try:
                logs = await self.app.opensearch_integration.search_logs(
                    query=query,
                    level=level,
                    workflow_id=workflow_id,
                    repo_path=repo_path,
                    start_time=start_time,
                    end_time=end_time,
                    size=size,
                )

                return {
                    "status": "success",
                    "logs": logs,
                    "total_found": len(logs),
                    "query_params": {
                        "query": query,
                        "level": level,
                        "workflow_id": workflow_id,
                        "repo_path": repo_path,
                        "start_time": start_time,
                        "end_time": end_time,
                        "size": size,
                    },
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: log search failures are returned as an error payload
                return {
                    "status": "error",
                    "error": f"Failed to search logs: {e}",
                    "logs": [],
                }

        @server.tool()
        async def mahavishnu_search_workflows(
            workflow_id: str | None = None,
            adapter: str | None = None,
            task_type: str | None = None,
            status: str | None = None,
            start_time: str | None = None,
            end_time: str | None = None,
            size: int = 100,
        ) -> dict[str, Any]:
            """Search workflows with various filters."""
            try:
                workflows = await self.app.opensearch_integration.search_workflows(
                    workflow_id=workflow_id,
                    adapter=adapter,
                    task_type=task_type,
                    status=status,
                    start_time=start_time,
                    end_time=end_time,
                    size=size,
                )

                return {
                    "status": "success",
                    "workflows": workflows,
                    "total_found": len(workflows),
                    "query_params": {
                        "workflow_id": workflow_id,
                        "adapter": adapter,
                        "task_type": task_type,
                        "status": status,
                        "start_time": start_time,
                        "end_time": end_time,
                        "size": size,
                    },
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: workflow search failures are returned as an error payload
                return {
                    "status": "error",
                    "error": f"Failed to search workflows: {e}",
                    "workflows": [],
                }

        @server.tool()
        async def mahavishnu_get_workflow_statistics() -> dict[str, Any]:
            """Get aggregate workflow statistics over the corpus.

            Do NOT use to enumerate specific workflows — use `mahavishnu_list_workflows`
            for that. Do NOT use for per-tool performance — use
            `mahavishnu_get_observability_metrics` for that.

            Returns a dict with `status` and `statistics` (status counts,
            duration distributions). Empty `statistics` means no workflows
            are indexed yet — not an error.

            Fails with `status="error"` if the workflow corpus is unreachable.

            Side effect: none.
            """
            try:
                stats = await self.app.opensearch_integration.get_workflow_stats()

                return {"status": "success", "statistics": stats}
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: workflow stats failures are returned as an error payload
                return {
                    "status": "error",
                    "error": f"Failed to get workflow statistics: {e}",
                    "statistics": {},
                }

        @server.tool()
        async def mahavishnu_get_log_statistics() -> dict[str, Any]:
            """Get aggregate log statistics.

            Do NOT use to read individual log lines — use `mahavishnu_search_logs` for
            that.

            Returns a dict with `status` and `statistics` (level counts,
            error rates by category). Empty `statistics` means no logs are
            indexed yet — not an error.

            Fails with `status="error"` if the log index is unreachable.

            Side effect: none.
            """
            try:
                stats = await self.app.opensearch_integration.get_log_stats()

                return {"status": "success", "statistics": stats}
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: log stats failures are returned as an error payload
                return {
                    "status": "error",
                    "error": f"Failed to get log statistics: {e}",
                    "statistics": {},
                }

        @server.tool()
        async def mahavishnu_get_recovery_metrics() -> dict[str, Any]:
            """Get metrics about error recovery and resilience operations.

            Do NOT use to trigger recovery — use `mahavishnu_heal_workflows` for that.

            Returns a dict with `status` and `metrics` (recovery attempt
            counts, success rates, mean-time-to-recover). Empty `metrics` is
            a valid output (no recovery operations have run yet).

            Fails with `status="error"` if the recovery subsystem is not
            initialized.

            Side effect: none.
            """
            try:
                metrics = await self.app.error_recovery_manager.get_recovery_metrics()

                return {"status": "success", "metrics": metrics}
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: recovery metrics failures are returned as an error payload
                return {
                    "status": "error",
                    "error": f"Failed to get recovery metrics: {e}",
                    "metrics": {},
                }

        @server.tool()
        async def mahavishnu_create_backup(backup_type: str = "full") -> dict[str, Any]:
            """Create a backup of the system.

            The backup id is assigned by the backup manager and returned in
            the response — callers cannot choose it. Use the returned id
            with `mahavishnu_restore_backup`.

            Args:
                backup_type: Type of backup to create (e.g. `full`).

            Returns:
                `{"status": "success", "backup_id": "...", "location": "...",
                "size_bytes": ..., "timestamp": "...", "message": "..."}`.

            Side effect: writes a new backup archive to the configured
            backup directory.
            """
            try:
                from ..core.backup_recovery import BackupManager

                backup_manager = BackupManager(self.app)

                backup_info = await backup_manager.create_backup(backup_type)

                return {
                    "status": "success",
                    "backup_id": backup_info.backup_id,
                    "location": backup_info.location,
                    "size_bytes": backup_info.size_bytes,
                    "timestamp": backup_info.timestamp.isoformat(),
                    "message": f"Backup {backup_info.backup_id} created successfully",
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: backup creation failures are returned as an error payload
                return {"status": "error", "error": f"Failed to create backup: {e}"}

        @server.tool()
        async def mahavishnu_list_backups() -> dict[str, Any]:
            """List available system backups.

            Do NOT use to create a backup — use `mahavishnu_create_backup` for that.
            Do NOT use to restore from a backup — use `mahavishnu_restore_backup` for
            that.

            Returns a dict with `backups` (list of `{backup_id, timestamp,
            size_bytes, location, status}`) and `total_count`. Empty
            `backups` means no backups have been taken yet — not an error.

            Fails with `status="error"` if the backup directory is
            unreachable.

            Side effect: none.
            """
            try:
                from ..core.backup_recovery import BackupManager

                backup_manager = BackupManager(self.app)

                backups = await backup_manager.list_backups()

                return {
                    "status": "success",
                    "backups": [
                        {
                            "backup_id": b.backup_id,
                            "timestamp": b.timestamp.isoformat(),
                            "size_bytes": b.size_bytes,
                            "location": b.location,
                            "status": b.status,
                        }
                        for b in backups
                    ],
                    "total_count": len(backups),
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: backup listing failures are returned as an error payload
                return {
                    "status": "error",
                    "error": f"Failed to list backups: {e}",
                    "backups": [],
                }

        @server.tool()
        async def mahavishnu_restore_backup(backup_id: str) -> dict[str, Any]:
            """Restore from a backup."""
            try:
                from ..core.backup_recovery import BackupManager

                backup_manager = BackupManager(self.app)

                success = await backup_manager.restore_backup(backup_id)

                return {
                    "status": "success" if success else "error",
                    "backup_id": backup_id,
                    "message": f"Restore {'completed' if success else 'failed'} for backup {backup_id}",
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: backup restore failures are returned as an error payload
                return {"status": "error", "error": f"Failed to restore backup: {e}"}

        @server.tool()
        async def mahavishnu_run_disaster_recovery_check() -> dict[str, Any]:
            """Run a disaster recovery check."""
            try:
                from ..core.backup_recovery import DisasterRecoveryManager

                dr_manager = DisasterRecoveryManager(self.app)

                results = await dr_manager.run_disaster_recovery_check()

                return {"status": "success", "results": results}
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: disaster recovery check failures are returned as an error payload
                return {
                    "status": "error",
                    "error": f"Failed to run disaster recovery check: {e}",
                }

        @server.tool()
        async def mahavishnu_heal_workflows() -> dict[str, Any]:
            """Start a background heal pass over failed workflows and DLQ tasks.

            Returns immediately instead of waiting for the pass. The pass runs
            in the background with the recovery manager's default bounds
            (10 workflows, 10 DLQ tasks, 300-second start deadline), heals
            eligible FAILED workflows and pending dead-letter tasks, and logs
            its summary (`found`, `healed`, `truncated`, `remaining`, DLQ
            pending/exhausted counts, errors) when it finishes. Only one pass
            started by this tool is in flight at a time; a failed pass is
            logged and does not affect the returned result.

            Returns a dict with `status`: `started` (a pass was started),
            `already_running` (a previous pass has not finished), or `error`
            (the recovery manager is unavailable). `started` and
            `already_running` carry a `message`; `error` carries `error`.

            Side effect: the background pass may re-execute workflows and
            mutate workflow/DLQ state; inspect `mahavishnu_list_workflows` and
            the DLQ health check for its results.
            """
            task = self._heal_task
            if task is not None and not task.done():
                return {
                    "status": "already_running",
                    "message": "A heal pass is already running in the background",
                }
            manager = getattr(self.app, "error_recovery_manager", None)
            if manager is None:
                return {"status": "error", "error": "Recovery manager not initialized"}

            async def _run_heal_pass() -> None:
                try:
                    summary = await manager.monitor_and_heal_workflows()
                except (
                    Exception
                ):  # background heal — the fire-and-forget task drops errors
                    logger.exception("Background heal pass failed")
                    return
                from ..core.resilience import log_heal_summary

                log_heal_summary(logger, "MCP heal pass", summary)

            task = asyncio.create_task(_run_heal_pass())
            self._heal_task = task

            def _clear_heal_task(finished: asyncio.Task[None]) -> None:
                if self._heal_task is finished:
                    self._heal_task = None

            task.add_done_callback(_clear_heal_task)
            return {
                "status": "started",
                "message": (
                    "Heal pass started in the background; it logs its summary "
                    "when it finishes"
                ),
            }

        @server.tool()
        async def mahavishnu_get_monitoring_dashboard() -> dict[str, Any]:
            """Get the canonical ecosystem status report.

            Do NOT use for raw per-tool metrics — use `mahavishnu_get_observability_metrics`
            or `mahavishnu_get_workflow_statistics` for that.

            Returns a dict with `status` and `ecosystem_status` (health roll-up
            across pools, recovery, and workflows).

            Fails with `status="error"` if any subsystem backing the report is
            unreachable.

            Side effect: none.
            """
            try:
                from ..core.ecosystem_status import (
                    EcosystemStatusService,
                    build_service_configs,
                )

                service = EcosystemStatusService(
                    service_configs=build_service_configs(),
                    recovery_provider=(
                        self.app if hasattr(self.app, "get_recovery_summary") else None
                    ),
                )
                report = await service.generate_report()
                return {
                    "status": "success",
                    "ecosystem_status": report.model_dump(mode="json"),
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: monitoring dashboard failures are returned as an error payload
                return {
                    "status": "error",
                    "error": f"Failed to get monitoring dashboard: {e}",
                }

        @server.tool()
        async def mahavishnu_get_active_alerts() -> dict[str, Any]:
            """Get currently-firing (non-acknowledged) alerts.

            Do NOT use to acknowledge or resolve alerts — use
            `mahavishnu_acknowledge_alert` for that.

            Returns a dict with `alerts` (list of `{id, timestamp, severity,
            type, title, description, details}`) and `count`. Empty `alerts`
            is a valid output (no alerts currently firing).

            Fails with `status="error"` if the monitoring subsystem is not
            initialized.

            Side effect: none.
            """
            try:
                if (
                    not self.app.monitoring_service
                    or not self.app.monitoring_service.alert_manager
                ):
                    return {
                        "status": "error",
                        "error": "Monitoring service not initialized",
                    }

                active_alerts = (
                    await self.app.monitoring_service.alert_manager.get_active_alerts()
                )

                return {
                    "status": "success",
                    "alerts": [
                        {
                            "id": alert.id,
                            "timestamp": alert.timestamp.isoformat(),
                            "severity": alert.severity.value,
                            "type": alert.type.value,
                            "title": alert.title,
                            "description": alert.description,
                            "details": alert.details,
                        }
                        for alert in active_alerts
                    ],
                    "count": len(active_alerts),
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: alert query failures are returned as an error payload
                return {"status": "error", "error": f"Failed to get active alerts: {e}"}

        @server.tool()
        async def mahavishnu_acknowledge_alert(
            alert_id: str, user: str
        ) -> dict[str, Any]:
            """Acknowledge an alert."""
            try:
                if not self.app.monitoring_service:
                    return {
                        "status": "error",
                        "error": "Monitoring service not initialized",
                    }

                success = await self.app.monitoring_service.acknowledge_alert(
                    alert_id, user
                )

                return {
                    "status": "success" if success else "error",
                    "message": f"Alert {alert_id} {'acknowledged' if success else 'failed to acknowledge'} by {user}",
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: alert acknowledge failures are returned as an error payload
                return {"status": "error", "error": f"Failed to acknowledge alert: {e}"}

        @server.tool()
        async def mahavishnu_trigger_test_alert(
            severity: str = "medium",
            title: str = "Test Alert",
            description: str = "This is a test alert",
        ) -> dict[str, Any]:
            """Trigger a test alert for testing purposes."""
            try:
                if (
                    not self.app.monitoring_service
                    or not self.app.monitoring_service.alert_manager
                ):
                    return {
                        "status": "error",
                        "error": "Monitoring service not initialized",
                    }

                from ..core.monitoring import AlertSeverity, AlertType

                # Convert string severity to enum
                try:
                    severity_enum = AlertSeverity(severity.lower())
                except ValueError:
                    return {
                        "status": "error",
                        "error": f"Invalid severity: {severity}. Valid values: low, medium, high, critical",
                    }

                alert = await self.app.monitoring_service.alert_manager.trigger_alert(
                    severity=severity_enum,
                    alert_type=AlertType.SYSTEM_HEALTH,
                    title=title,
                    description=description,
                    details={"test_alert": True},
                )

                return {
                    "status": "success",
                    "alert_id": alert.id,
                    "message": f"Test alert created with ID: {alert.id}",
                }
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: test alert failures are returned as an error payload
                return {
                    "status": "error",
                    "error": f"Failed to trigger test alert: {e}",
                }

        @server.tool()
        async def mahavishnu_flush_metrics() -> dict[str, Any]:
            """Force flush all pending metrics to exporters."""
            try:
                if not self.app.observability:
                    return {
                        "status": "warning",
                        "message": "Observability system not initialized, nothing to flush",
                    }

                await self.app.observability.flush_metrics()

                return {"status": "success", "message": "Metrics flushed successfully"}
            except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: metrics flush failures are returned as an error payload
                return {"status": "error", "error": f"Failed to flush metrics: {e}"}

        @server.tool()
        async def mahavishnu_list_adapters() -> dict[str, Any]:
            """List registered engine adapters with per-adapter health.

            Do NOT use to dispatch work — use `mahavishnu_pool_route_execute` for that.
            Do NOT use for one-off adapter queries — use
            `mahavishnu_get_capability_result` for that.

            Returns a dict keyed by adapter name with `enabled`, `health`,
            `type`, `features`, and `routable`, plus a top-level
            `routing_disabled` list from `adapters.routing_disabled`.
            Missing adapters are absent from the result (not present with
            `enabled: false`).

            Fails with `status="error"` if any adapter's health probe
            times out.

            Side effect: each adapter's `get_health()` may issue a network
            probe to its backing service.
            """
            from mahavishnu.core.workflow_execution import _routing_disabled_types

            disabled_names = sorted(
                adapter_type.value for adapter_type in _routing_disabled_types(self.app)
            )
            disabled_set = set(disabled_names)
            adapters_info = {}
            for name, adapter in self.app.adapters.items():
                try:
                    health = await adapter.get_health()
                    # Get additional adapter-specific information
                    adapter_details = {
                        "enabled": True,
                        "health": health,
                        "type": type(adapter).__name__,
                        "features": [],  # This could be expanded based on adapter capabilities
                        "routable": name not in disabled_set,
                    }

                    # Add specific features based on adapter type
                    if name == "llamaindex":
                        adapter_details["features"] = [
                            "RAG",
                            "Document Ingestion",
                            "Semantic Search",
                        ]
                    elif name == "prefect":
                        adapter_details["features"] = [
                            "Workflow Orchestration",
                            "Task Scheduling",
                            "State Management",
                        ]
                    elif name == "agno":
                        adapter_details["features"] = [
                            "AI Agents",
                            "Multi-Agent Systems",
                            "Tool Integration",
                        ]

                    adapters_info[name] = adapter_details
                except Exception as e:  # noqa: BLE001, RUF100  # mcp_tool_handler: per-adapter health probe failures are reported in the adapters map
                    adapters_info[name] = {
                        "enabled": True,
                        "health": {"status": "unhealthy", "error": str(e)},
                        "type": type(adapter).__name__
                        if "adapter" in locals()
                        else "Unknown",
                        "features": [],
                        "routable": name not in disabled_set,
                    }

            return {
                "adapters": adapters_info,
                "count": len(adapters_info),
                "available_names": list(adapters_info.keys()),
                "routing_disabled": disabled_names,
            }

        @server.tool()
        async def get_health() -> dict[str, Any]:
            """Get overall health status of the system.

            The body comes from
            :func:`mahavishnu.core.health_aggregator.build_mahavishnu_health_body`
            -- the same builder the HTTP ``GET /health`` route uses -- so
            the MCP ``get_health()`` tool and the HTTP route cannot
            disagree. Per ``mcp-backend-wiring-discipline.md``,
            disagreement between the two surfaces is a bug; before this
            the route hand-rolled its own check set and never called the
            canonical aggregator, so one process answered HTTP 200
            ``"ok"`` and MCP 503 ``"degraded"`` at the same instant.

            Returns:
                The canonical health body: ``status``
                (``healthy``/``warming_up``/``degraded``/``failed``),
                ``checks`` (every feed -- the canonical subsystem feeds
                plus the MCP-local signer / plan-index / sweeper
                feeds, each carrying its ``source``), ``canonical_checks``,
                ``reason_codes``, ``data_feeds_ok``,
                ``aggregate_duration_ms``, ``http_status``, plus the
                legacy ``service``/``version``/``uptime_seconds``/
                ``timestamp`` fields v1 API consumers read.
            """
            from ..core.health_aggregator import build_mahavishnu_health_body
            from .bootstrap import collect_component_checks

            try:
                component_checks = await collect_component_checks(self)
                uptime = (datetime.now(UTC) - self._startup_time).total_seconds()

                body, _status_code = build_mahavishnu_health_body(
                    repo="mahavishnu",
                    service_name="mahavishnu",
                    version=__version__,
                    uptime_seconds=uptime,
                    component_checks=component_checks,
                    settings=self.app.config,
                )
                return body
            except (
                Exception
            ) as e:  # MCP tool error handler — broad catch is the documented contract
                logger.exception("get_health: aggregator delegation failed")
                return {
                    "status": "unhealthy",
                    "error": str(e),
                    "timestamp": datetime.now(UTC).isoformat(),
                }

        @server.tool()
        async def mahavishnu_get_tool_versions(
            tool_name: str | None = None,
        ) -> dict[str, Any]:
            """Get version metadata for MCP tools."""
            from mahavishnu.mcp.tool_versions import TOOL_VERSIONS, get_tool_version

            if tool_name:
                version = get_tool_version(tool_name)
                if version is None:
                    return {
                        "status": "not_found",
                        "tool_name": tool_name,
                        "error": f"Tool '{tool_name}' not in version registry",
                    }
                return {
                    "status": "success",
                    "tool_name": tool_name,
                    "version": version,
                }

            return {
                "status": "success",
                "versions": dict(TOOL_VERSIONS),
                "total_tools": len(TOOL_VERSIONS),
                "server_version": __version__,
            }

        @server.tool()
        async def discover_tools(
            query: str | None = None,
            capability: str | None = None,
        ) -> dict[str, Any]:
            """Search for available MCP tools by name or capability.

            Args:
                query: Optional substring filter applied to tool names.
                capability: Optional capability gate. When ``"ready"``,
                    include the current routable-worker snapshot in the
                    response so callers can correlate tool availability
                    with the worker capability layer.

            Returns:
                Dict summarizing loaded + not-loaded tools, plus profile
                metadata. When ``capability="ready"`` is supplied, the
                response also includes ``routable_workers`` — the same
                list the pool router uses — so downstream code can decide
                whether tool listings should respect it.
            """
            from mahavishnu.core.config import MahavishnuSettings
            from mahavishnu.mcp.tool_versions import TOOL_VERSIONS
            from mahavishnu.mcp.tools.profiles import (
                FULL_REGISTRATIONS,
                PROFILE_REGISTRATIONS,
                get_active_profile,
            )
            from mahavishnu.workers.capabilities import select_routable_workers

            profile = get_active_profile()

            # Collect names of currently registered tools from the FastMCP
            # server via the public 3.x introspection API. The previous
            # private-attribute poke (``_tool_manager``, ``_tools``) was
            # broken by FastMCP 3.x and returned stale data.
            try:
                registered_names = {t.name for t in await server.list_tools()}
            except Exception:  # noqa: BLE001, RUF100  # mcp_tool_handler: tool listing failures report an empty loaded-tool set
                registered_names = set()

            # All known tools from the version registry
            all_known = set(TOOL_VERSIONS.keys())

            # Apply query filter
            if query:
                q = query.lower()
                all_known = {n for n in all_known if q in n.lower()}
                registered_names = {n for n in registered_names if q in n.lower()}

            not_loaded = sorted(all_known - registered_names)
            loaded = sorted(registered_names & all_known)

            # Profile information
            profile_methods = PROFILE_REGISTRATIONS.get(profile, FULL_REGISTRATIONS)

            response: dict[str, Any] = {
                "status": "success",
                "profile": profile.value,
                "query": query,
                "capability": capability,
                "loaded_tools": loaded,
                "loaded_count": len(loaded),
                "not_loaded_tools": not_loaded,
                "not_loaded_count": len(not_loaded),
                "total_known": len(all_known),
                "profile_methods_scheduled": profile_methods,
                "hint": (
                    "Set MAHAVISHNU_TOOL_PROFILE=full to load all tools, "
                    "or switch to 'standard' for daily development."
                ),
            }

            # Surface routable workers when the caller asked for a
            # capability snapshot. These are the rows whose static
            # prerequisites are met; the pool layer narrows that further
            # to the pool-capable set, so a worker can be routable here
            # and still not spawnable by a pool.
            if capability == "ready":
                settings = MahavishnuSettings()
                response["routable_workers"] = select_routable_workers(
                    settings=settings,
                )
            return response

        # T18: Wire mahavishnu_tasks_handoff_to_workflow (Bodai task system dispatch edge).
        # The gate compares the two repos' shared envelopes field-for-field
        # and SKIPS registration on drift — a version skew must cost the
        # fleet the handoff edge, not the orchestrator. Registration
        # activates automatically once the installed session-buddy carries
        # the link channel.
        from .tools.tasks_handoff import register_tasks_handoff_tools
        from .tools.tasks_handoff_gate import (
            tasks_handoff_to_workflow_available,
        )
        from .tools.tasks_session_buddy_client import (
            get_session_buddy_task_client,
        )

        if tasks_handoff_to_workflow_available():
            register_tasks_handoff_tools(
                self.server,
                session_buddy_client=get_session_buddy_task_client(),
                workflow_dispatch_fn=self._dispatch_task_workflow,
            )
        else:
            logger.warning(
                "mahavishnu_tasks_handoff_to_workflow NOT wired — the installed "
                "session-buddy does not provide a usable task-system "
                "contract (missing, outdated, or failing to import). "
                "The gate logs the exact cause; if it is version skew, "
                "publish a session-buddy that carries the link channel "
                "and install it into this venv, and registration "
                "activates on the next start."
            )

    async def _dispatch_task_workflow(
        self,
        *,
        prompt: str,
        adapter: str = "prefect",
        repo: str | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Start a durable workflow for the task handoff, fire-and-forget.

        The workflow runs in the BACKGROUND: this returns as soon as the
        workflow id exists, while the workflow is still running. That is
        what makes the orphan case recoverable — the workflow is alive
        when the task's binding is written, so a failure to write it
        leaves something the sweeper can re-link.

        ``repo`` scopes the run to ONE repository. An unscoped durable
        workflow fans out over every repository in the catalog, which
        for a single task is a fleet-wide run; the handoff refuses an
        unscoped dispatch rather than doing that.

        Implements: REQ-007, REQ-008
        """
        import uuid

        from mahavishnu.core.workflow_execution import dispatch_workflow_async

        # The envelope's routing type is AI_TASK, so the workflow id the
        # dispatcher mints from it is ``wf_<hex>_ai_task`` — the shape
        # written into session-buddy's ``Task.workflow_id``, and the one
        # the read path's guard accepts.
        #
        # req: REQ-C02
        envelope = TaskEnvelope(
            routing_type=TaskType.AI_TASK,
            id=f"wf_{uuid.uuid4().hex[:8]}_ai_task",
            params=TaskParams(operation="ai_task", prompt=prompt),
            # The handoff is repo-scoped: ``repo`` is the one path the
            # task names, and the scope is the server's to record.
            control=TaskControlParams(repos=[repo] if repo else []),
        )
        task = envelope.for_adapter(adapter)
        return await dispatch_workflow_async(
            self.app,
            task,
            adapter,
            repos=[repo] if repo else None,
        )

    async def start(
        self,
        host: str = "127.0.0.1",
        port: int = 3000,
        *,
        uvicorn_config: dict[str, Any] | None = None,
    ) -> None:
        """Start the MCP server.

        Args:
            host: Bind host for the HTTP listener.
            port: Bind port for the HTTP listener.
            uvicorn_config: Optional dict passed through to
                :func:`mahavishnu.mcp.lifecycle.start_server`. When
                ``None`` the historical default
                ``{"timeout_graceful_shutdown": 30}`` applies. The
                launchd-driven ``scripts/launch_mcp.py`` path threads
                the launcher's config through so REQ-007 wins.
        """
        await _start_server_helper(
            self, host=host, port=port, uvicorn_config=uvicorn_config
        )

    async def run_async(
        self,
        *,
        transport: str,
        host: str,
        port: int,
        uvicorn_config: dict[str, Any] | None,
    ) -> None:
        """Satisfy ``mcp_common.server.launcher.run_with_uvicorn_config``'s duck-typed contract.

        The launcher's HTTP path calls
        ``server.run_async(transport="http", host=, port=,
        uvicorn_config=)``. We route through :meth:`start` so the full
        lifecycle (post-listener lifespan: signer feed, plan_index,
        task_orphan_sweeper) actually runs and the launcher-passed
        ``uvicorn_config`` is honored end-to-end.

        Replaces the previous ``scripts/launch_mcp.py:_RunAsyncAdapter``
        shim, which bypassed ``start()`` to thread ``uvicorn_config``
        through directly — at the cost of leaving the three health
        feeds in permanent ``warming_up``. See C1 plan
        (2026-10-03) and the lifespan spec
        (``docs/specs/2026-10-04-mcp-lifespan-plan-index-init.md``) for
        context.

        Args:
            transport: Transport name. Only ``"http"`` is supported
                here; the launcher also passes ``"stdio"`` to the
                FastMCP-shaped servers it constructs, but mahavishnu's
                ``FastMCPServer`` is HTTP-only (no stdio transport
                adapter). Any other value raises ``ValueError``.
            host: Bind host.
            port: Bind port.
            uvicorn_config: Dict passed verbatim to FastMCP's
                ``run_http_async``. May be ``None``; the lifecycle
                helper applies its 30s-graceful-shutdown fallback in
                that case.
        """
        if transport != "http":
            raise ValueError(
                f"FastMCPServer only supports transport='http', got {transport!r}"
            )
        await self.start(host=host, port=port, uvicorn_config=uvicorn_config)

    async def stop(self) -> None:
        """Stop the MCP server and cleanup resources."""
        await _stop_server_helper(self)

    async def apply_tool_profile(self) -> None:
        """Apply the W0 tool profile to the underlying FastMCP server.

        Wires ``mcp_common.tools.dispatch._apply_tool_profile`` (the async
        helper) with the mahavishnu-specific ``PROFILE_REGISTRATIONS`` and
        ``REGISTRATION_MAP``. Must be awaited from an async context — the
        sync ``apply_tool_profile`` wrapper raises RuntimeError when called
        from inside a running event loop, which is the case for any
        pytest-asyncio test.

        The W0 helper is invoked with ``self.server`` (the FastMCP), not
        ``self`` (the FastMCPServer wrapper). The W0 helper calls
        ``server.list_tools()`` and ``server.add_tool()`` on the FastMCP.
        The per-group functions in REGISTRATION_MAP need access to
        ``self.app.config``, ``self.terminal_manager``, etc. — they
        recover the wrapper via the ``_mhv_server`` back-reference set
        in ``__init__``.

        W0.5 API: passes ``mandatory_groups=MAHAVISHNU_MANDATORY_GROUPS`` so
        the helper force-registers health/ecosystem/workflow/webhook at every
        profile. The pre-W0.5 ``mandatory_tools`` parameter (conflated dispatch
        driver + subset check) is now deprecated; mcp-common retains it as a
        backward-compatible alias for ``mandatory_groups``. Requires
        mcp-common>=0.18.0 (see pyproject.toml).
        """
        await _apply_tool_profile(
            self.server,
            profile_env_var="MAHAVISHNU_TOOL_PROFILE",
            registrations=PROFILE_REGISTRATIONS,  # ty: ignore[invalid-argument-type]
            registration_map=REGISTRATION_MAP,
            register_all_fn=None,
            mandatory_groups=MAHAVISHNU_MANDATORY_GROUPS,
            yaml_loader=settings_yaml_loader,
        )
        self._update_registered_tool_metrics()

    async def register_worktree_tools(self):
        """Register worktree management tools."""
        await _register_worktree_tools_helper(self)


async def run_server(config=None):
    """Run the MCP server."""
    server = FastMCPServer(config)
    await server.start()
