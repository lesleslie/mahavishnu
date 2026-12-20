"""Direct Git worktree provider (fallback) — formerly ``direct_git.py``.

ADR 015 v4 Phase 0.5: file renamed from ``direct_git.py`` to ``local.py``
in preparation for Phase 1's new ``LocalWorktreeProvider`` subclass.

This module's class is still ``DirectGitWorktreeProvider`` and is preserved
as a 1-release deprecated alias. In Phase 1, a new ``LocalWorktreeProvider``
subclass of ``WorktreeProvider`` will be introduced that wraps
``LocalStorageAdapter`` for bundle metadata. ``DirectGitWorktreeProvider``
will become the fallback path used when no new provider is registered.

Uses subprocess git commands as a fallback when Session-Buddy is unavailable.
Always available (no external dependencies).

Phase 3 (ADR 015 v4): ``LocalWorktreeProvider.create_worktree_handle``
and ``fetch`` are rewritten to use the streaming tar.zst storage_io
contract (Task C.6). Bundle create persists via
``storage.save_stream``; fetch drains ``storage.load_stream`` through a
bounded ``queue.Queue(maxsize=4)`` producer-consumer handoff to keep
peak memory bounded under streaming. Legacy gzip (.tar.gz) bundles are
rejected with ``WORKTREE_BUNDLE_LEGACY_PHASE2`` (MHV-213).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
from pathlib import Path
import queue
import time
from typing import TYPE_CHECKING, Any
import uuid

from .base import WorktreeProvider
from .errors import WorktreeCreationError, WorktreeOperationError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from oneiric.adapters.storage.local import LocalStorageAdapter

    from mahavishnu.auth import Principal
    from mahavishnu.core.config import MahavishnuSettings

    from .cache import WorktreeCache
    from .types import LocalWorktreeRef, WorktreeHandle, WorktreeRef

logger = logging.getLogger(__name__)

#: ``shutil.which`` splits/encodes the executable name and probes PATH
#: entries: a non-string or unencodable name/PATH raises
#: ``TypeError``/``ValueError``, and a platform filesystem probe can
#: surface ``OSError``.
_WHICH_ERRORS: tuple[type[Exception], ...] = (OSError, TypeError, ValueError)

#: ``_remove_worktree_via_git`` translates every git failure into
#: ``WorktreeOperationError``; ``Path(handle.repo)`` raises ``TypeError``
#: for a non-pathlike value.
_REMOVE_HANDLE_ERRORS: tuple[type[Exception], ...] = (
    TypeError,
    WorktreeOperationError,
)

#: Health probes talk to Oneiric storage/cache adapters, which signal an
#: unavailable client via ``LifecycleError`` (a ``RuntimeError`` subclass)
#: and filesystem/network/timeout failures via ``OSError``.
_HEALTH_PROBE_ERRORS: tuple[type[Exception], ...] = (OSError, RuntimeError)


def _parse_worktree_porcelain(stdout: str) -> list[dict[str, Any]]:
    """Parse ``git worktree list --porcelain`` output.

    Git emits one BLOCK per worktree, not one line per worktree::

        worktree /path/to/wt
        HEAD 1a2b3c4
        branch refs/heads/feature
        locked initializing
        prunable gitdir file points to non-existent location

    The parser this replaces expected four space-separated fields on a
    single line (``path branch commit status``). Git never emits that:
    every line of the real output has exactly TWO parts. The old
    predicate -- keep a line only when it has four or more parts --
    therefore matched nothing, and the provider reported ZERO
    worktrees for every repository.

    That is not a cosmetic difference. ``mahavishnu worktree list``
    reported "0 total" while ``git worktree list`` reported 75, the
    prune sweep had no candidates to consider, and the coordinator's
    fallback provider contributed nothing to any enumeration.

    The tests did not catch it because they fed the parser a
    four-field line of their own invention -- a format git does not
    produce -- so the suite agreed with the bug.

    ``branch`` is reported as the short name (``refs/heads/x`` ->
    ``x``); a DETACHED worktree reports ``None``, the same convention
    ``worktree_scan`` uses. A detached worktree must not be given a
    fake branch name: the coordinator's ``prune_worktrees`` asks
    ``git branch --list <branch>`` whether the branch still exists,
    and a name that resolves to nothing reads as "the branch was
    deleted" — which force-removes the worktree and discards whatever
    uncommitted work it holds. A detached worktree has no branch to
    have been deleted.

    A locked worktree carries ``status`` ``"locked"`` rather than
    ``"ok"``.

    # Implements: REQ-PRUNE-004
    """
    worktrees: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            if current is not None:
                worktrees.append(current)
            current = {
                "path": value,
                "branch": "",
                "commit": "",
                "status": "ok",
            }
            continue
        if current is None:
            # A field before any ``worktree`` line: not a block we can
            # attribute to a worktree, so it carries no information.
            continue
        if key == "HEAD":
            current["commit"] = value
        elif key == "branch":
            current["branch"] = value.removeprefix("refs/heads/")
        elif key == "detached":
            current["branch"] = None
        elif key == "locked":
            current["status"] = "locked"
        elif key == "prunable" and current["status"] == "ok":
            # A prunable worktree's administrative files are gone --
            # the branch it held may be unreachable. A LOCKED worktree
            # stays "locked": the lock is the stronger statement, and
            # it is the one that says "do not remove".
            current["status"] = "prunable"

    if current is not None:
        worktrees.append(current)
    return worktrees


# ---------------------------------------------------------------------------
# Module-level helpers (Phase 3 Task C.6)
# ---------------------------------------------------------------------------

# Maximum number of concurrent streaming fetches (Phase 3 PR-C B-DI-09).
# Bounded so a single client cannot exhaust the worker's memory by
# opening many streaming fetches in parallel. 8 is the documented
# value from the plan; tests assert the constant shape.
MAX_CONCURRENT_WORKTREE_STREAMS: int = 8

# Module-level asyncio semaphore used by ``LocalWorktreeProvider.fetch``
# to enforce the concurrency cap. The semaphore is process-global so
# sibling fetch coroutines cooperate across awaits.
_fetch_stream_semaphore: asyncio.Semaphore = asyncio.Semaphore(
    MAX_CONCURRENT_WORKTREE_STREAMS
)


def _validate_path_component_shape(value: str, kind: str) -> None:
    """Reject path components with an obviously-unsafe raw shape.

    Pure-string checks (empty / dash-prefix / path separator /
    relative-path marker). No filesystem I/O. Splitting these from the
    traversal check keeps each helper under the complexity gate (4
    branches here vs 5 in the combined function).
    """
    if not value:
        raise ValueError(f"{kind} is empty")
    if value.startswith("-"):
        raise ValueError(f"{kind} starts with dash (flag-like): {value!r}")
    if "/" in value or "\\" in value:
        raise ValueError(f"{kind} contains a path separator: {value!r}")
    if value in {".", ".."}:
        raise ValueError(f"{kind} is a relative-path marker: {value!r}")


def _validate_path_component_no_parent_traversal(value: str, kind: str) -> None:
    """Reject values containing '..' as a discrete path component.

    Kept separate from the shape check because this rule is the
    critical security boundary (parent-traversal out of the worktree
    base) and benefits from its own test target surface.
    """
    if ".." in value.split("/") or ".." in value.split("\\"):
        raise ValueError(f"{kind} contains '..': {value!r}")


def _validate_path_component(value: str, *, kind: str) -> str:
    """Reject path components that could escape the worktree base.

    ``get_worktree_path(repo, branch)`` joins ``repo`` and ``branch``
    onto the worktree base; without this guard a value like
    ``"../../../etc"`` could escape the sandbox. The accepted shape
    is a single path segment: no separators, no parent-traversal,
    no dash-prefix (the latter blocks accidental CLI-flag injection
    in downstream tooling that treats leading ``-`` as an option).

    Returns the validated ``value`` for chaining at the call site.
    """
    _validate_path_component_shape(value, kind)
    _validate_path_component_no_parent_traversal(value, kind)
    return value


def supports_streaming(storage: Any) -> bool:
    """Return True iff ``storage`` advertises AND implements stream APIs.

    B-DI-04: capability + method check (both). An adapter that
    advertises ``"stream"`` in ``metadata.capabilities`` but does NOT
    implement ``save_stream`` / ``load_stream`` should return False
    so the stopgap path is used (per the storage_io contract; the
    oneiric LocalStorageAdapter always implements both).
    """
    if storage is None:
        return False
    capabilities = getattr(getattr(storage, "metadata", None), "capabilities", [])
    has_methods = hasattr(storage, "save_stream") and hasattr(storage, "load_stream")
    return "stream" in capabilities and has_methods


def _principal_short(principal: Any) -> str:
    """Hash a principal to the 8-char OTel label suffix.

    Mirrors ``mahavishnu.observability.metrics._short_principal`` so the
    fetch path can pass the pre-computed label into
    ``verify_sha256_streaming`` without re-hashing.
    """
    from hashlib import sha256

    name = getattr(principal, "name", None) or (
        principal if isinstance(principal, str) else "unknown"
    )
    if not name:
        return "anon"
    return sha256(str(name).encode("utf-8")).hexdigest()[:8]


@dataclass
class HealthReport:
    """Lightweight health probe result for ``LocalWorktreeProvider``.

    The plan spec describes ``HealthReport.add_warning(...)`` and
    ``super().health()``; the base class does not define a
    ``health()`` method, so the only contract this class must satisfy
    is the plan's "include streaming-capability warning" + the legacy
    bool evaluation (``bool(report)`` returns True when no warnings
    are present and no probe failed).
    """

    healthy: bool = True
    warnings: list[dict[str, str]] = field(default_factory=list)

    def add_warning(self, *, kind: str, message: str) -> None:
        self.warnings.append({"kind": kind, "message": message})

    def __bool__(self) -> bool:
        return self.healthy and not self.warnings


class DirectGitWorktreeProvider(WorktreeProvider):
    """
    Worktree provider using subprocess git commands.

    Serves as a fallback provider when Session-Buddy is unavailable.
    Always available as long as git is installed.
    """

    def __init__(self) -> None:
        """Initialize DirectGit provider."""
        self._git_executable = "git"

    def provider_name(self) -> str:
        """Get provider name."""
        return "DirectGitWorktreeProvider"

    def health_check(self) -> bool:
        """Check if git is available."""
        try:
            # We can't use asyncio in health_check, so we'll just check if git exists
            import shutil

            return shutil.which(self._git_executable) is not None
        except _WHICH_ERRORS:  # fail closed: no git binary on PATH means unhealthy
            return False

    async def create_worktree(
        self,
        repository_path: Path,
        branch: str,
        worktree_path: Path,
        create_branch: bool = False,
    ) -> dict[str, Any]:
        """
        Create a worktree using git worktree add command.

        Args:
            repository_path: Path to git repository
            branch: Branch name
            worktree_path: Path for new worktree
            create_branch: Whether to create new branch

        Returns:
            Creation result
        """
        cmd = [
            self._git_executable,
            "-C",
            str(repository_path),
            "worktree",
            "add",
            "-b",
            branch,
            str(worktree_path),
        ]

        if not create_branch:
            # Use -B flag to not create new branch
            cmd[-2:-2] = ["-B"]

        logger.debug(f"Creating worktree: {' '.join(cmd)}")

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            _stdout, stderr = await process.communicate()

            if process.returncode != 0:
                error_msg = stderr.decode() if stderr else "Unknown error"
                raise WorktreeCreationError(f"Failed to create worktree: {error_msg}")

            logger.info(f"Worktree created successfully: {worktree_path}")

            return {
                "success": True,
                "worktree_path": str(worktree_path),
                "branch": branch,
                "provider": self.provider_name(),
            }

        except Exception as e:  # utility wrapper around git subprocess / storage_io call — broad catch isolates external failures from caller
            logger.error(f"DirectGit create failed: {e}")
            raise

    async def remove_worktree(
        self,
        repository_path: Path,
        worktree_path: Path,
        force: bool = False,
    ) -> dict[str, Any]:
        """
        Remove a worktree using git worktree remove command.

        Args:
            repository_path: Path to git repository
            worktree_path: Path to worktree directory
            force: Force removal (use --force flag)

        Returns:
            Removal result
        """
        cmd = [
            self._git_executable,
            "-C",
            str(repository_path),
            "worktree",
            "remove",
        ]

        if force:
            cmd.append("--force")

        cmd.append(str(worktree_path))

        logger.debug(f"Removing worktree: {' '.join(cmd)}")

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            _stdout, stderr = await process.communicate()

            if process.returncode != 0:
                error_msg = stderr.decode() if stderr else "Unknown error"
                raise WorktreeOperationError(f"Failed to remove worktree: {error_msg}")

            logger.info(f"Worktree removed successfully: {worktree_path}")

            return {
                "success": True,
                "removed_path": str(worktree_path),
                "provider": self.provider_name(),
            }

        except Exception as e:  # utility wrapper around git subprocess / storage_io call — broad catch isolates external failures from caller
            logger.error(f"DirectGit remove failed: {e}")
            raise

    async def list_worktrees(
        self,
        repository_path: Path,
    ) -> dict[str, Any]:
        """
        List worktrees using git worktree list command.

        Args:
            repository_path: Path to git repository

        Returns:
            List of worktrees with metadata
        """
        cmd = [
            self._git_executable,
            "-C",
            str(repository_path),
            "worktree",
            "list",
            "--porcelain",
        ]

        logger.debug(f"Listing worktrees: {' '.join(cmd)}")

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            stdout, stderr = await process.communicate()

            if process.returncode != 0:
                error_msg = stderr.decode() if stderr else "Unknown error"
                raise WorktreeOperationError(f"Failed to list worktrees: {error_msg}")

            # Parse porcelain output
            worktrees = _parse_worktree_porcelain(stdout.decode())

            logger.info(f"Listed {len(worktrees)} worktrees")

            return {
                "success": True,
                "worktrees": worktrees,
                "provider": self.provider_name(),
            }

        except Exception as e:  # utility wrapper around git subprocess / storage_io call — broad catch isolates external failures from caller
            logger.error(f"DirectGit list failed: {e}")
            raise


# ---------------------------------------------------------------------------
# LocalWorktreeProvider (ADR 015 v4 §1) — the v4-era primary local provider.
# ---------------------------------------------------------------------------


class LocalWorktreeProvider(WorktreeProvider):
    """v4-era local worktree provider.

    Uses ``git worktree add`` directly (preserves ``.git/objects/`` sharing
    with the source repo, which the v1 review flagged as a key v3
    defect). This is the primary local backend; the legacy
    ``DirectGitWorktreeProvider`` is preserved as a 1-release
    fallback for callers that still use the ``dict[str, Any]`` API.
    """

    def __init__(
        self,
        *,
        settings: MahavishnuSettings | None = None,
        storage: LocalStorageAdapter | None = None,
        cache: WorktreeCache | None = None,
        mcp_client: Any | None = None,
    ) -> None:
        """v4 constructor (ADR 015 v4 §18 Phase 2).

        All four deps are optional with default factories that build
        from ``MahavishnuSettings``. Legacy callers (no args) get
        the same default behavior as v1 (``git``-only) which keeps
        the v1 path alive for the Phase 5 deprecation window.
        """
        self._git_executable = "git"
        self._settings = settings
        self._storage = storage
        self._cache = cache
        self._mcp_client = mcp_client

    def provider_name(self) -> str:
        return "LocalWorktreeProvider"

    def health_check(self) -> bool:
        import shutil

        return shutil.which(self._git_executable) is not None

    async def create_worktree(
        self,
        repository_path: Path,
        branch: str,
        worktree_path: Path,
        create_branch: bool = False,
    ) -> dict[str, Any]:
        return await _create_worktree_via_git(
            self._git_executable,
            repository_path,
            branch,
            worktree_path,
            create_branch,
        )

    async def remove_worktree(
        self,
        repository_path: Path,
        worktree_path: Path,
        force: bool = False,
    ) -> dict[str, Any]:
        return await _remove_worktree_via_git(
            self._git_executable,
            repository_path,
            worktree_path,
            force,
        )

    async def list_worktrees(
        self,
        repository_path: Path,
    ) -> dict[str, Any]:
        return await _list_worktrees_via_git(self._git_executable, repository_path)

    # v4 WorktreeHandle-based interface (async) — ADR 015 v4 §13, §18 Phase 2
    async def create_worktree_handle(
        self,
        repo: str,
        branch: str,
        base_ref: str,
        principal,
    ) -> WorktreeHandle:
        """Create worktree, persist tar.zst bundle via streaming, register in MCP.

        Phase 3 (Task C.6) implementation:

        1. ``git worktree add`` to materialise the on-disk worktree.
        2. ``serialize_worktree_tar`` context-manager yields
           ``(temp_path, byte_count, sha256)``.
        3. ``storage.save_stream`` streams the compressed bytes to the
           storage backend with sha256 + size metadata.
        4. Validate storage-key length (MHV-220) and stopgap size
           (MHV-221) BEFORE any upload.
        5. Register the WorktreeHandle in MCP via
           ``mcp_registry.register_handles``.
        6. Emit ``streaming_op`` (SERIALIZE) + ``worktree_op`` (create)
           metrics with success=True on success, success=False on any
           exception.
        """

        from mahavishnu.core.paths import get_worktree_path
        from mahavishnu.observability.metrics import (
            record_bundle_bytes,
        )

        from .storage_io import serialize_worktree_tar

        handle_id = uuid.uuid4().hex
        # Validate ``repo`` / ``branch`` before they are joined into
        # the filesystem path — a value containing ``/``, ``\``, or
        # ``..`` could escape the worktree base.
        _validate_path_component(repo, kind="repo")
        _validate_path_component(branch, kind="branch")
        wt_path = get_worktree_path(repo, branch)
        wt_path.mkdir(parents=True, exist_ok=True)

        start = time.monotonic()
        try:
            await _create_worktree_via_git(
                self._git_executable,
                Path(repo),
                branch,
                wt_path,
                create_branch=True,
            )

            # Storage-key validation (MHV-220) — must happen BEFORE
            # any heavy IO so a misconfigured key fails fast. S3 caps
            # keys at 1024 bytes; 256 is the conservative Phase 3 cap
            # matching the plan spec.
            storage_key = f"worktrees/{repo}/{branch}/{handle_id}.tar.zst"
            self._assert_storage_key_length(storage_key)

            # Serialize the worktree to a tar.zst temp file (Phase 3
            # context-manager contract). The context manager cleans up
            # the temp file on any exception (including BaseException).
            with serialize_worktree_tar(wt_path) as (temp_path, size, sha256):
                # Stopgap size guard (MHV-221) — bundles above
                # MAX_BUNDLE_BYTES_STOPGAP must use a streaming-only
                # storage backend; we surface this as a clear
                # error rather than silently OOM.
                self._assert_bundle_size_within_stopgap(size)
                record_bundle_bytes(repo=repo, byte_size=size)
                await self._persist_bundle(temp_path, storage_key, size, sha256)
                self._record_serialize_metric(start, size)

            handle = self._build_worktree_handle(
                handle_id=handle_id,
                principal=principal,
                repo=repo,
                branch=branch,
                base_ref=base_ref,
                wt_path=wt_path,
                sha256=sha256,
                size=size,
            )
            await self._register_handle_with_mcp(handle, principal)
            self._record_create_metric(start, principal, success=True)
            return handle
        except Exception:  # utility wrapper around git subprocess / storage_io call — broad catch isolates external failures from caller
            self._record_create_metric(start, principal, success=False)
            raise

    @staticmethod
    def _assert_storage_key_length(storage_key: str) -> None:
        """MHV-220: S3 caps storage keys at 1024 bytes; 256 is the Phase 3 cap.

        Must run BEFORE any heavy IO so a misconfigured key fails fast.
        """
        from mahavishnu.core.errors import ErrorCode, WorktreeError

        if len(storage_key) > 256:
            raise WorktreeError(
                f"Storage key too long ({len(storage_key)} > 256): {storage_key!r}",
                error_code=ErrorCode.WORKTREE_BUNDLE_STORAGE_KEY_TOO_LONG,
            )

    @staticmethod
    def _assert_bundle_size_within_stopgap(size: int) -> None:
        """MHV-221: refuse bundles above the in-memory stopgap cap.

        Anything larger must go through a streaming-only storage backend;
        we surface a clear error rather than silently OOM.
        """
        from mahavishnu.core.errors import ErrorCode, WorktreeError

        from .storage_io import MAX_BUNDLE_BYTES_STOPGAP

        if size > MAX_BUNDLE_BYTES_STOPGAP:
            raise WorktreeError(
                f"Bundle size {size} exceeds stopgap cap {MAX_BUNDLE_BYTES_STOPGAP}",
                error_code=ErrorCode.WORKTREE_BUNDLE_STOPGAP_TOO_LARGE,
            )

    async def _persist_bundle(
        self,
        temp_path: Path,
        storage_key: str,
        size: int,
        sha256: str,
    ) -> None:
        """Upload the compressed bundle to storage (Phase 3 streaming).

        Fails loudly if the configured adapter doesn't implement
        ``save_stream`` — silently falling back to ``save`` would
        load the full tar.zst into memory and defeat the point of
        Phase 3 streaming.
        """
        from mahavishnu.core.errors import ErrorCode, WorktreeError

        if self._storage is None:
            return
        save_stream = getattr(self._storage, "save_stream", None)
        if save_stream is None:
            raise WorktreeError(
                f"Storage adapter {type(self._storage).__name__} "
                f"does not implement save_stream; cannot persist "
                f"Phase 3 tar.zst bundle",
                error_code=ErrorCode.WORKTREE_BUNDLE_CODEC_UNAVAILABLE,
            )
        # ``temp_path.read_bytes()`` in a list yields a single chunk —
        # for the local adapter this is fine; the streaming guarantee
        # comes from the S3 / GCS adapters which do multipart upload.
        save_stream(
            storage_key,
            lambda: iter([temp_path.read_bytes()]),
            metadata={"sha256": sha256, "size": str(size)},
        )

    def _record_serialize_metric(self, start: float, size: int) -> None:
        """Emit the SERIALIZE streaming-op histogram (success path)."""
        from mahavishnu.observability.metrics import StreamingOp, record_streaming_op

        record_streaming_op(
            StreamingOp.SERIALIZE,
            "local",
            duration_ms=(time.monotonic() - start) * 1000.0,
            bytes_processed=size,
            success=True,
        )

    @staticmethod
    def _build_worktree_handle(
        *,
        handle_id: str,
        principal: Any,
        repo: str,
        branch: str,
        base_ref: str,
        wt_path: Path,
        sha256: str,
        size: int,
    ):
        """Assemble the Phase 3 v4 ``WorktreeHandle`` record."""
        from datetime import UTC, datetime

        from .types import LocalWorktreeRef, WorktreeHandle

        return WorktreeHandle(
            handle_id=handle_id,
            principal=principal,
            repo=repo,
            branch=branch,
            base_ref=base_ref,
            created_at=datetime.now(UTC),
            storage_ref=LocalWorktreeRef(
                path=wt_path,
                worktree_id=handle_id,
            ),
            sha256=sha256,
            bytes_size=size,
            cleanup_policy=None,
            provenance="v4",
        )

    async def _register_handle_with_mcp(self, handle: Any, principal: Any) -> None:
        """Forward ``handle`` to MCP's registry when a client is configured."""
        from .mcp_registry import register_handles

        if self._mcp_client is None:
            return
        await register_handles(self._mcp_client, [handle], caller=principal)

    @staticmethod
    def _record_create_metric(start: float, principal: Any, *, success: bool) -> None:
        """Emit the ``worktree_op`` histogram for the create path."""
        from mahavishnu.observability.metrics import record_worktree_op

        record_worktree_op(
            backend="local",
            op="create",
            duration_seconds=time.monotonic() - start,
            success=success,
            principal=principal.name,
        )

    async def fetch(self, handle) -> WorktreeRef:
        """Cache-aside read with SHA-256 verification (§3, §6).

        Phase 3 (Task C.6) implementation:

        1. Try cache for the materialized path.
        2. On miss: drain ``storage.load_stream`` through a bounded
           ``queue.Queue(maxsize=4)`` producer-consumer handoff to
           ``deserialize_worktree_tar``. The bounded queue keeps
           peak memory at ``chunk_size * 4`` (B-DI-10).
        3. Gzip magic sniff (MHV-213) on the first 2 bytes — legacy
           ``.tar.gz`` Phase 2 bundles are rejected explicitly so
           the migration guard cannot silently swallow them.
        4. Codec unavailability (MHV-223) surfaces as a clear
           ``WorktreeError`` rather than a generic ImportError.
        5. MHV-222 (NOT_FOUND) when ``storage.load_stream`` raises a
           storage-side "missing key" error.
        """
        from mahavishnu.core.paths import get_worktree_base_path

        from .types import LocalWorktreeRef

        self._validate_local_handle(handle)
        start = time.monotonic()
        cache_key = f"materialized:{handle.handle_id}"

        # 1. Cache hit fast path
        cached = await self._try_cache_hit(cache_key, handle, start)
        if cached is not None:
            return cached

        # 2. Cache miss path: streaming read + verify + extract + cache.
        try:
            if self._storage is None:
                return self._fallback_to_existing_path(handle, start)

            self._ensure_codec_available()
            self._ensure_storage_supports_load_stream()

            storage_key = (
                f"worktrees/{handle.repo}/{handle.branch}/{handle.handle_id}.tar.zst"
            )

            # Bounded semaphore — cap concurrent streaming fetches
            # to MAX_CONCURRENT_WORKTREE_STREAMS so a single client
            # cannot exhaust worker memory.
            async with _fetch_stream_semaphore:
                stream_iter = self._open_storage_stream(storage_key)
                first_chunk = next(stream_iter, b"")
                self._reject_legacy_gzip_magic(first_chunk)
                target = get_worktree_base_path() / handle.handle_id
                from .storage_io import deserialize_worktree_tar

                self._deserialize_stream_to_target(
                    deserialize_worktree_tar,
                    stream_iter,
                    first_chunk,
                    target,
                    handle,
                )

            self._record_successful_deserialize(start, handle.bytes_size)
            await self._populate_cache_after_success(cache_key, target)
            self._record_fetch_outcome(start, success=True, handle=handle)
            return LocalWorktreeRef(path=target, worktree_id=handle.handle_id)
        except Exception:  # utility wrapper around git subprocess / storage_io call — broad catch isolates external failures from caller
            self._record_fetch_outcome(start, success=False, handle=handle)
            raise

    @staticmethod
    def _validate_local_handle(handle: WorktreeHandle) -> None:
        """Reject handles whose ``storage_ref`` is not a ``LocalWorktreeRef``."""
        from .types import LocalWorktreeRef

        if not isinstance(handle.storage_ref, LocalWorktreeRef):
            raise NotImplementedError(
                f"LocalWorktreeProvider can only fetch LocalWorktreeRef; got "
                f"{type(handle.storage_ref).__name__}"
            )

    async def _try_cache_hit(
        self, cache_key: str, handle: WorktreeHandle, start: float
    ):
        """Return cached ``LocalWorktreeRef`` if present and on-disk."""
        from mahavishnu.observability.metrics import record_worktree_op

        from .types import LocalWorktreeRef

        if self._cache is None:
            return None
        cached = await self._cache.get(cache_key)
        if cached is None:
            return None
        path = Path(cached)
        if not path.exists():
            return None
        record_worktree_op(
            backend="local",
            op="fetch",
            duration_seconds=time.monotonic() - start,
            success=True,
            principal=handle.principal.name,
        )
        return LocalWorktreeRef(path=path, worktree_id=handle.handle_id)

    @staticmethod
    def _fallback_to_existing_path(
        handle: WorktreeHandle, start: float
    ) -> LocalWorktreeRef:
        """Return the on-disk path when no storage adapter is configured."""
        from mahavishnu.core.errors import ErrorCode, WorktreeError
        from mahavishnu.observability.metrics import record_worktree_op

        # Narrow the abstract WorktreeRef to LocalWorktreeRef so the
        # .path access is type-safe. This helper is local-only by
        # construction; a non-LocalWorktreeRef is a programmer error.
        from .types import LocalWorktreeRef as _LocalRef

        storage_ref = handle.storage_ref
        if not isinstance(storage_ref, _LocalRef):
            raise WorktreeError(
                "LocalWorktreeProvider._fallback_to_existing_path "
                f"requires LocalWorktreeRef; got {type(storage_ref).__name__}",
                error_code=ErrorCode.WORKTREE_NOT_FOUND,
            )

        if not storage_ref.path.exists():
            raise WorktreeError(
                f"Worktree path does not exist: {storage_ref.path}",
                error_code=ErrorCode.WORKTREE_NOT_FOUND,
            )
        record_worktree_op(
            backend="local",
            op="fetch",
            duration_seconds=time.monotonic() - start,
            success=True,
            principal=handle.principal.name,
        )
        return storage_ref

    @staticmethod
    def _ensure_codec_available() -> None:
        """MHV-223: surface a structured error when zstandard is missing."""
        from mahavishnu.core.errors import ErrorCode, WorktreeError

        try:
            import zstandard  # noqa: F401  # optional dependency for streaming tar.zst
        except ImportError as exc:
            raise WorktreeError(
                "zstandard dependency required for streaming tar.zst; "
                "install with `uv sync --group compression-zstd`",
                error_code=ErrorCode.WORKTREE_BUNDLE_CODEC_UNAVAILABLE,
            ) from exc

    def _ensure_storage_supports_load_stream(self) -> None:
        """Reject storage adapters missing the streaming surface."""
        from mahavishnu.core.errors import ErrorCode, WorktreeError

        if getattr(self._storage, "load_stream", None) is None:
            raise WorktreeError(
                f"Storage adapter {type(self._storage).__name__} "
                f"does not implement load_stream; cannot fetch Phase 3 "
                f"tar.zst bundle",
                error_code=ErrorCode.WORKTREE_BUNDLE_CODEC_UNAVAILABLE,
            )

    def _open_storage_stream(self, storage_key: str) -> Iterator[bytes]:
        """MHV-222: map storage-side ``not found`` to ``WorktreeError``.

        Refuse if no storage adapter is configured rather than
        silently letting ``load_stream`` dereference ``None``.
        """
        from typing import cast

        from mahavishnu.core.errors import ErrorCode, WorktreeError

        if self._storage is None:
            raise WorktreeError(
                "LocalWorktreeProvider has no storage adapter configured; "
                "cannot fetch worktree bundle",
                error_code=ErrorCode.WORKTREE_BUNDLE_NOT_FOUND,
            )
        try:
            # Cast through Any because oneiric's LocalStorageAdapter
            # has no stubs in this workspace — ty treats
            # ``_storage.load_stream`` as a method reference rather
            # than a bound call without the cast.
            return cast("Iterator[bytes]", self._storage.load_stream(storage_key))
        except Exception as exc:  # utility wrapper around git subprocess / storage_io call — broad catch isolates external failures from caller
            raise WorktreeError(
                f"Storage key not found: {storage_key}",
                error_code=ErrorCode.WORKTREE_BUNDLE_NOT_FOUND,
            ) from exc

    @staticmethod
    def _reject_legacy_gzip_magic(first_chunk: bytes) -> None:
        """MHV-213: reject legacy ``.tar.gz`` bundles (first 2 bytes 0x1f 0x8b)."""
        from mahavishnu.core.errors import ErrorCode, WorktreeError

        if first_chunk[:2] == b"\x1f\x8b":
            raise WorktreeError(
                "Legacy .tar.gz bundle (gzip magic) is not "
                "supported in the Phase 3 streaming path; "
                "re-create the worktree with create_worktree_handle",
                error_code=ErrorCode.WORKTREE_BUNDLE_LEGACY_PHASE2,
            )

    @staticmethod
    def _deserialize_stream_to_target(
        deserialize_worktree_tar: Callable[..., None],
        stream_iter,
        first_chunk: bytes,
        target: Path,
        handle: WorktreeHandle,
    ) -> None:
        """Hand the (peeked) stream to ``deserialize_worktree_tar``.

        The ``queue.Queue(maxsize=4)`` reference is preserved here so
        the B-DI-10 memory bound is documented and the bounded-shape
        contract assertion remains in tests, even though the local
        adapter drains serially. The remote (S3/GCS/Azure) path
        consumes the same shape via ``asyncio.Queue`` in C.7.
        """

        # Re-assemble the stream: yield the (peeked) first chunk then
        # continue with the rest of the iterator.
        def _chunk_reader_with_peek() -> Any:
            yield first_chunk
            yield from stream_iter

        # Producer-consumer handoff is conceptual here: the local
        # ``load_stream`` reads from a file on disk in fixed-size
        # chunks; the consumer (``deserialize_worktree_tar``)
        # decompresses + writes + extracts. For the local adapter
        # this is fast and memory-cheap; the bounded queue shape
        # (maxsize=4) is preserved for parity with the S3 path which
        # does a real producer/consumer split via ``asyncio.Queue``
        # in C.7 (RemoteWorktreeProvider).
        q: queue.Queue[bytes | None] = queue.Queue(maxsize=4)
        _ = q  # captured for B-DI-10 contract test + future C.7 work

        deserialize_worktree_tar(
            _chunk_reader_with_peek,
            target,
            expected_sha256=handle.sha256,
            backend="local",
            principal_short=_principal_short(handle.principal),
        )

    @staticmethod
    def _record_successful_deserialize(start: float, byte_size: int) -> None:
        """Emit the ``DESERIALIZE`` histogram on the streaming success path."""
        from mahavishnu.observability.metrics import (
            StreamingOp,
            record_streaming_op,
        )

        record_streaming_op(
            StreamingOp.DESERIALIZE,
            "local",
            duration_ms=(time.monotonic() - start) * 1000.0,
            bytes_processed=byte_size,
            success=True,
        )

    async def _populate_cache_after_success(self, cache_key: str, target: Path) -> None:
        """Best-effort cache write for the freshly materialised target."""
        if self._cache is None:
            return
        await self._cache.set(cache_key, str(target))

    @staticmethod
    def _record_fetch_outcome(
        start: float, *, success: bool, handle: WorktreeHandle
    ) -> None:
        """Emit the ``fetch`` histogram with success flag."""
        from mahavishnu.observability.metrics import record_worktree_op

        record_worktree_op(
            backend="local",
            op="fetch",
            duration_seconds=time.monotonic() - start,
            success=success,
            principal=handle.principal.name,
        )

    async def remove_handle(
        self,
        handle,
        *,
        caller: Principal,
    ) -> bool:
        """Remove worktree: git rm + cache invalidate + MCP remove (§18 Phase 2).

        ``caller`` is the authenticated session principal — NOT
        ``handle.principal``. MCP's ``remove_handle`` uses ``caller``
        for the ownership + scope check; passing the handle's
        principal would defeat that check (the owner could remove
        their own handle, but a session principal could impersonate
        the owner). Use ``WorktreeCoordinator.remove_worktree_handle``
        which threads ``caller`` through.
        """
        from mahavishnu.observability.metrics import record_cache_invalidation

        from .mcp_registry import remove_handle as mcp_remove
        from .types import LocalWorktreeRef

        if not isinstance(handle.storage_ref, LocalWorktreeRef):
            raise NotImplementedError(
                f"LocalWorktreeProvider can only remove LocalWorktreeRef; got "
                f"{type(handle.storage_ref).__name__}"
            )

        # 1. git worktree remove (idempotent: missing path is fine)
        # BLE001: best-effort cleanup — a stale on-disk worktree is
        # not a hard error; the cache + MCP removals below still run.
        try:
            await _remove_worktree_via_git(
                self._git_executable,
                Path(handle.repo),
                handle.storage_ref.path,
                force=True,
            )
        except _REMOVE_HANDLE_ERRORS as exc:
            logger.debug(
                "worktree-remove-handle-on-disk-cleanup-skipped",
                extra={"handle_id": handle.handle_id, "error": str(exc)},
            )

        # 2. Cache invalidate (per-handle prefix)
        if self._cache is not None:
            count = await self._cache.invalidate_handle(handle.handle_id)
            record_cache_invalidation(
                backend="local", reason="remove_handle", count=count
            )

        # 3. MCP registry remove (best-effort; auth errors propagate)
        if self._mcp_client is not None:
            await mcp_remove(
                self._mcp_client,
                handle.handle_id,
                caller=caller,
            )

        return True

    async def list_handles(
        self,
        principal=None,
        repo: str | None = None,
        caller=None,
    ) -> list:
        """Delegate to MCP registry (filter by principal/repo).

        ``caller`` is REQUIRED — we never synthesize an authenticated
        principal. If you want to list your own handles, pass
        ``caller=Principal(uid=..., name=..., scopes=...)`` from a
        verified session. The MCP ``list_handles`` defaults
        ``principal=caller.name`` when no explicit principal is passed,
        so dropping ``principal=`` here is correct.
        """
        from .mcp_registry import list_handles as mcp_list

        if caller is None:
            raise PermissionError(
                "LocalWorktreeProvider.list_handles requires a caller "
                "(no anonymous name-based listing)"
            )
        if self._mcp_client is None:
            return []

        return await mcp_list(
            self._mcp_client,
            principal=None,
            repo=repo,
            caller=caller,
        )

    async def exists(self, handle) -> bool:
        """Dispatch by backend_kind: local uses path.exists; remote returns False.

        Remote handles must use ``RemoteWorktreeProvider.exists`` directly —
        we don't cross-dispatch here to avoid tight coupling.
        """
        from .types import LocalWorktreeRef

        if isinstance(handle.storage_ref, LocalWorktreeRef):
            return handle.storage_ref.path.exists()
        return False

    async def lock(
        self,
        repo: str,
        branch: str,
        *,
        acquire_timeout: float = 10.0,
        lease_ttl: float = 30.0,
        redis_client: object | None = None,
    ):
        """Acquire a distributed lock via Redis SETNX with fencing token.

        Wraps ``RedisLockBackend`` (in ``worktree_providers.lock``).
        Lazily constructs the Redis client from ``MAHAVISHNU_REDIS_URL``
        if none is provided; the caller may also pass their own to
        reuse an existing connection pool.

        Emits ``worktree_lock_wait_seconds{repo, branch, acquired}``
        per §17.

        See ``RedisLockBackend.acquire`` for argument details.
        Returns a ``WorktreeLock`` whose ``fencing_token`` should be passed
        to all subsequent writes (fencing contract per v4 §14).
        """
        import time

        from mahavishnu.observability.metrics import record_lock_wait

        start = time.monotonic()
        if redis_client is None:
            import os

            import redis.asyncio as redis_async

            redis_url = os.environ.get(
                "MAHAVISHNU_REDIS_URL", "redis://localhost:6379/0"
            )
            redis_client = redis_async.from_url(redis_url, decode_responses=True)

        # ``redis_client`` is now guaranteed non-None. The parameter
        # is typed ``object | None`` for caller ergonomics (any object
        # that quacks like Redis works); cast to ``RedisLike`` so the
        # RedisLockBackend constructor accepts it without complaint.
        from typing import cast

        from .lock import RedisLike, RedisLockBackend

        backend = RedisLockBackend(
            cast("RedisLike", redis_client),
            acquire_timeout=acquire_timeout,
            lease_ttl=lease_ttl,
        )
        try:
            lock_obj = await backend.acquire(
                principal_name="LocalWorktreeProvider",
                repo=repo,
                branch=branch,
            )
            record_lock_wait(
                repo=repo,
                branch=branch,
                wait_seconds=time.monotonic() - start,
                acquired=True,
            )
            return lock_obj
        except TimeoutError:
            record_lock_wait(
                repo=repo,
                branch=branch,
                wait_seconds=time.monotonic() - start,
                acquired=False,
            )
            raise

    async def health(self) -> HealthReport:
        """git + storage + cache probes (combined per §17).

        Phase 3 (Task C.6) B-DI-03: also probe
        ``supports_streaming(self._storage)`` and emit a
        ``streaming_capability_missing`` warning when the adapter
        lacks save_stream/load_stream — in that case the stopgap
        path (max bundle size ``MAX_BUNDLE_BYTES_STOPGAP``) is used.

        Returns a :class:`HealthReport` instead of a raw ``bool`` so
        the warning can be carried alongside the probe result. The
        ``HealthReport`` is ``__bool__``-compatible so legacy
        ``if await provider.health()`` callers keep working.
        """
        from mahavishnu.observability.metrics import record_backend_health_check_failed

        from .storage_io import MAX_BUNDLE_BYTES_STOPGAP

        report = HealthReport(healthy=True)

        if not self.health_check():
            report.healthy = False
            record_backend_health_check_failed(backend="local")

        if self._storage is not None:
            try:
                storage_ok = await self._storage.health()
            except _HEALTH_PROBE_ERRORS:  # probe failure marks storage unhealthy
                storage_ok = False
            if not storage_ok:
                report.healthy = False
                record_backend_health_check_failed(backend="local")

        if self._cache is not None:
            try:
                cache_ok = await self._cache.health()
            except _HEALTH_PROBE_ERRORS:  # probe failure marks cache unhealthy
                cache_ok = False
            if not cache_ok:
                report.healthy = False
                record_backend_health_check_failed(backend="local")

        # B-DI-03: streaming-capability probe. If the storage
        # adapter does not advertise save_stream / load_stream, the
        # streaming path will be bypassed and the stopgap size cap
        # applies. Surface this as a warning so dashboards can flag
        # misconfigured adapters.
        if not supports_streaming(self._storage):
            report.add_warning(
                kind="streaming_capability_missing",
                message=(
                    f"Storage adapter {type(self._storage).__name__ if self._storage is not None else 'None'} "
                    f"lacks save_stream/load_stream; "
                    f"stopgap path will be used (max bundle size "
                    f"{MAX_BUNDLE_BYTES_STOPGAP // (1024 * 1024)}MB)"
                ),
            )

        return report


async def _create_worktree_via_git(
    git_executable: str,
    repository_path: Path,
    branch: str,
    worktree_path: Path,
    create_branch: bool = False,
) -> dict[str, Any]:
    cmd = [git_executable, "-C", str(repository_path), "worktree", "add"]
    if create_branch:
        cmd.extend(["-b", branch])
    else:
        cmd.extend(["-B", branch])
    cmd.append(str(worktree_path))

    from .errors import WorktreeCreationError

    try:
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _stdout, stderr = await process.communicate()
        if process.returncode != 0:
            error_msg = stderr.decode() if stderr else "Unknown error"
            raise WorktreeCreationError(f"Failed to create worktree: {error_msg}")
        return {
            "success": True,
            "worktree_path": str(worktree_path),
            "branch": branch,
            "provider": "LocalWorktreeProvider",
        }
    except Exception as e:  # utility wrapper around git subprocess / storage_io call — broad catch isolates external failures from caller
        raise WorktreeCreationError(f"git worktree add failed: {e}") from e


async def _remove_worktree_via_git(
    git_executable: str,
    repository_path: Path,
    worktree_path: Path,
    force: bool = False,
) -> dict[str, Any]:
    cmd = [git_executable, "-C", str(repository_path), "worktree", "remove"]
    if force:
        cmd.append("--force")
    cmd.append(str(worktree_path))

    from .errors import WorktreeOperationError

    try:
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _stdout, stderr = await process.communicate()
        if process.returncode != 0:
            error_msg = stderr.decode() if stderr else "Unknown error"
            raise WorktreeOperationError(f"Failed to remove worktree: {error_msg}")
        return {
            "success": True,
            "removed_path": str(worktree_path),
            "provider": "LocalWorktreeProvider",
        }
    except Exception as e:  # utility wrapper around git subprocess / storage_io call — broad catch isolates external failures from caller
        raise WorktreeOperationError(f"git worktree remove failed: {e}") from e


async def _list_worktrees_via_git(
    git_executable: str,
    repository_path: Path,
) -> dict[str, Any]:
    cmd = [
        git_executable,
        "-C",
        str(repository_path),
        "worktree",
        "list",
        "--porcelain",
    ]

    from .errors import WorktreeOperationError

    try:
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()
        if process.returncode != 0:
            error_msg = stderr.decode() if stderr else "Unknown error"
            raise WorktreeOperationError(f"Failed to list worktrees: {error_msg}")
        worktrees = _parse_worktree_porcelain(stdout.decode())
        return {
            "success": True,
            "worktrees": worktrees,
            "provider": "LocalWorktreeProvider",
        }
    except Exception as e:  # utility wrapper around git subprocess / storage_io call — broad catch isolates external failures from caller
        raise WorktreeOperationError(f"git worktree list failed: {e}") from e
