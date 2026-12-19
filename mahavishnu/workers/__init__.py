"""Mahavishnu Worker System.

Provides worker orchestration for headless AI execution across terminals
with real-time progress tracking and Session-Buddy integration.

After Plan v3 Phase 4.5b (legacy-worker-removal), the following surfaces
were retired: ``apple-container``, ``e2b-sandbox``, ``generic_shell``,
``openclaw_gateway``, ``crow``, ``application``, ``a2a``,
``protocol``, plus the capability caches ``_cache.py`` / ``_static.py``.
The canonical orchestration layer is now ``mahavishnu/pools/``; the
isolated-worker legacy surface is reduced to ``shepherd_backend`` only
(see ``docs/decisions/2026-09-24-legacy-worker-deprecation.md``).

Available Worker Types (after the row review of 2026-12-15):
    AI Assistants: terminal-claude (until the merge-review pilot
        passes), terminal-pax (opt-in; landed with Task 17),
        terminal-crow (ACP; the factory builds it — see
        mahavishnu/workers/acp_backend.py)
    Isolated: terminal-shepherd (only)
    No other built-in row remains. The 39 rows retired by that review
    (see docs/decisions/2026-12-14-pax-only-worker-surfaces.md) are
    no longer registered; the earlier legacy purge had already deleted
    their modules.

Re-exports are resolved lazily (PEP 562). The eager version of this module
cost ~6.5 s of import time: ~2.4 s in ``shepherd_backend`` (which pulls the
``shepherd`` SDK -> ``vcs_core``) and ~3.5 s in ``manager`` (-> ``capabilities``
-> ``mahavishnu.websocket.server`` -> ``mcp_common`` -> ``fastmcp``). The
merge gate runs ``scripts/regenerate_execution_index.py --check``, which
reaches the pool registry and therefore this package, so the import cost
lands directly on every merge.

Nothing is lost by deferring: the workers package registers no worker type,
pool type or adapter at import time, and no module in it mutates shared
state outside its own namespace. The only module-level mutation is
``workers/registry.py``'s ``WORKER_REGISTRY.update(_load_local_workers())``,
which fills that module's own dict and therefore still runs before the dict
is handed out. The Prometheus metrics registered by
``workers/capabilities/_observability.py`` are still registered in every
process that needs them, because ``mahavishnu/pools/mahavishnu_pool.py``
imports ``..workers.manager`` directly rather than through this package.
``from mahavishnu.workers import X`` keeps working for every name in
``__all__``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    from mahavishnu.workers.acp_backend import (
        AcpAgentClient,
        AcpAgentError,
        AcpWorker,
    )
    from mahavishnu.workers.base import BaseWorker, WorkerResult, WorkerStatus
    from mahavishnu.workers.cloud_worker import CloudWorker, CloudWorkerConfig
    from mahavishnu.workers.manager import WorkerManager
    from mahavishnu.workers.registry import (
        WORKER_REGISTRY,
        WorkerCategory,
        WorkerConfig,
        get_worker_config,
        get_worker_entry,
        get_workers_by_category,
        list_worker_types,
        resolve_worker_type,
        validate_worker_dependencies,
    )
    from mahavishnu.workers.shepherd_backend import (
        ShepherdBackendError,
        ShepherdBackendWorker,
        ShepherdJailUnavailableError,
        probe_host_capability,
    )

__all__ = [
    "WORKER_REGISTRY",
    "AcpAgentClient",
    "AcpAgentError",
    "AcpWorker",
    "BaseWorker",
    "CloudWorker",
    "CloudWorkerConfig",
    "ShepherdBackendError",
    "ShepherdBackendWorker",
    "ShepherdJailUnavailableError",
    "WorkerCategory",
    "WorkerConfig",
    "WorkerManager",
    "WorkerResult",
    "WorkerStatus",
    "get_worker_config",
    "get_worker_entry",
    "get_workers_by_category",
    "list_worker_types",
    "probe_host_capability",
    "resolve_worker_type",
    "validate_command",
    "validate_worker_dependencies",
]


# Each value is a zero-arg callable that performs a hardcoded local import.
# No dynamic string ever reaches importlib -- satisfies CWE-706 / semgrep N802.
def _lazy_validate_command() -> Callable[..., Any]:
    from mahavishnu.workers._exec_guard import validate_command

    return validate_command


def _lazy_acp_agent_client() -> type[AcpAgentClient]:
    from mahavishnu.workers.acp_backend import AcpAgentClient

    return AcpAgentClient


def _lazy_acp_agent_error() -> type[AcpAgentError]:
    from mahavishnu.workers.acp_backend import AcpAgentError

    return AcpAgentError


def _lazy_acp_worker() -> type[AcpWorker]:
    from mahavishnu.workers.acp_backend import AcpWorker

    return AcpWorker


def _lazy_base_worker() -> type[BaseWorker]:
    from mahavishnu.workers.base import BaseWorker

    return BaseWorker


def _lazy_worker_result() -> type[WorkerResult]:
    from mahavishnu.workers.base import WorkerResult

    return WorkerResult


def _lazy_worker_status() -> type[WorkerStatus]:
    from mahavishnu.workers.base import WorkerStatus

    return WorkerStatus


def _lazy_cloud_worker() -> type[CloudWorker]:
    from mahavishnu.workers.cloud_worker import CloudWorker

    return CloudWorker


def _lazy_cloud_worker_config() -> type[CloudWorkerConfig]:
    from mahavishnu.workers.cloud_worker import CloudWorkerConfig

    return CloudWorkerConfig


def _lazy_worker_manager() -> type[WorkerManager]:
    from mahavishnu.workers.manager import WorkerManager

    return WorkerManager


def _lazy_worker_registry() -> dict[str, WorkerConfig]:
    from mahavishnu.workers.registry import WORKER_REGISTRY

    return WORKER_REGISTRY


def _lazy_worker_category() -> type[WorkerCategory]:
    from mahavishnu.workers.registry import WorkerCategory

    return WorkerCategory


def _lazy_worker_config() -> type[WorkerConfig]:
    from mahavishnu.workers.registry import WorkerConfig

    return WorkerConfig


def _lazy_get_worker_config() -> Callable[..., Any]:
    from mahavishnu.workers.registry import get_worker_config

    return get_worker_config


def _lazy_get_worker_entry() -> Callable[..., Any]:
    from mahavishnu.workers.registry import get_worker_entry

    return get_worker_entry


def _lazy_get_workers_by_category() -> Callable[..., Any]:
    from mahavishnu.workers.registry import get_workers_by_category

    return get_workers_by_category


def _lazy_list_worker_types() -> Callable[..., Any]:
    from mahavishnu.workers.registry import list_worker_types

    return list_worker_types


def _lazy_resolve_worker_type() -> Callable[..., Any]:
    from mahavishnu.workers.registry import resolve_worker_type

    return resolve_worker_type


def _lazy_validate_worker_dependencies() -> Callable[..., Any]:
    from mahavishnu.workers.registry import validate_worker_dependencies

    return validate_worker_dependencies


def _lazy_shepherd_backend_error() -> type[ShepherdBackendError]:
    from mahavishnu.workers.shepherd_backend import ShepherdBackendError

    return ShepherdBackendError


def _lazy_shepherd_backend_worker() -> type[ShepherdBackendWorker]:
    from mahavishnu.workers.shepherd_backend import ShepherdBackendWorker

    return ShepherdBackendWorker


def _lazy_shepherd_jail_unavailable_error() -> type[ShepherdJailUnavailableError]:
    from mahavishnu.workers.shepherd_backend import ShepherdJailUnavailableError

    return ShepherdJailUnavailableError


def _lazy_probe_host_capability() -> Callable[..., Any]:
    from mahavishnu.workers.shepherd_backend import probe_host_capability

    return probe_host_capability


_LAZY_IMPORTERS: dict[str, Callable[[], Any]] = {
    "WORKER_REGISTRY": _lazy_worker_registry,
    "AcpAgentClient": _lazy_acp_agent_client,
    "AcpAgentError": _lazy_acp_agent_error,
    "AcpWorker": _lazy_acp_worker,
    "BaseWorker": _lazy_base_worker,
    "CloudWorker": _lazy_cloud_worker,
    "CloudWorkerConfig": _lazy_cloud_worker_config,
    "ShepherdBackendError": _lazy_shepherd_backend_error,
    "ShepherdBackendWorker": _lazy_shepherd_backend_worker,
    "ShepherdJailUnavailableError": _lazy_shepherd_jail_unavailable_error,
    "WorkerCategory": _lazy_worker_category,
    "WorkerConfig": _lazy_worker_config,
    "WorkerManager": _lazy_worker_manager,
    "WorkerResult": _lazy_worker_result,
    "WorkerStatus": _lazy_worker_status,
    "get_worker_config": _lazy_get_worker_config,
    "get_worker_entry": _lazy_get_worker_entry,
    "get_workers_by_category": _lazy_get_workers_by_category,
    "list_worker_types": _lazy_list_worker_types,
    "probe_host_capability": _lazy_probe_host_capability,
    "resolve_worker_type": _lazy_resolve_worker_type,
    "validate_command": _lazy_validate_command,
    "validate_worker_dependencies": _lazy_validate_worker_dependencies,
}


#: The package's own submodules, resolvable as attributes on first use.
#:
#: Before this module went lazy, its eager imports left every submodule
#: bound as an attribute of the package, so ``workers.base`` resolved
#: without an explicit import. ``from mahavishnu.workers import base``
#: still works through the import system on its own, but plain attribute
#: access does not -- and
#: ``tests/unit/test_worker_status_identity.py`` reads
#: ``inspect.getsource(workers.base)`` and depends on it.
#:
#: The names are enumerated so a caller-supplied string never reaches
#: ``importlib``.
_LAZY_MODULES: frozenset[str] = frozenset(
    {
        "_exec_guard",
        "_shell_task",
        "acp_backend",
        "base",
        "capabilities",
        "cloud_worker",
        "contract",
        "manager",
        "registry",
        "shell_backend",
        "shepherd_backend",
    }
)


def __getattr__(name: str) -> Any:
    """Lazy import to avoid heavy initialization on package import."""
    if importer := _LAZY_IMPORTERS.get(name):
        return importer()
    if name in _LAZY_MODULES:
        from importlib import import_module
        import sys

        module_name = f"{__name__}.{name}"
        if module_name in sys.modules:
            return sys.modules[module_name]
        return import_module(f".{name}", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """Expose the public re-exports to ``dir()`` and tab-completion."""
    return sorted({*globals(), *__all__, *_LAZY_MODULES})
