"""cron_core — pure planner for one rebuild cycle.

Separated from cron.py so it can be unit-tested without asyncio.
Exposes `discover_records()` so the CLI orchestrator (Task 15) can
reuse the same scan logic.

Round-3 BLOCKER fix: this cycle acquires a MCP-backed mutex before
touching any records and releases it after the cycle completes
(success or failure). Holder format is `<hostname_hash[:8]>/<pid>`;
lock TTL is REBUILD_LOCK_TTL_SECONDS = 60s; if the existing holder
is older than the TTL, this cycle takes over (stale-PID takeover).

DLQ semantics: transient MCP write failures append to
`plan_index/meta/recent_errors` (a bounded JSON list, max 20 entries,
30-day TTL). Failures are non-fatal — the rebuilder continues with the
remaining records.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import socket
import subprocess
import time
from typing import TYPE_CHECKING, Any, Protocol
import uuid

import yaml

from mahavishnu.plan_index import PlanId
from mahavishnu.plan_index.errors import PlanRebuildLockedError
from mahavishnu.plan_index.paths import errors_log_path
from mahavishnu.plan_index.rebuild import PlanIndexRebuilder
from mahavishnu.plan_index.record import PlanRecord

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from mahavishnu.plan_index.store import PlanIndexStore
    from mahavishnu.plan_index.types import RequirementDict

__all__ = [
    "RebuildOutcome",
    "discover_records",
    "run_rebuild_cycle",
]

RECENT_ERRORS_MAX = 20
RECENT_ERRORS_TTL_DAYS = 30
ENTITIES_COUNT_KEY = "plan_index/meta/entities_count"
CYCLES_TOTAL_KEY = "plan_index/meta/cycles_total"
SUCCESS_CYCLES_KEY = "plan_index/meta/successful_cycles_total"
ERRORS_TOTAL_KEY = "plan_index/meta/errors_total"
LAST_REBUILD_MS_KEY = "plan_index/meta/last_rebuild_ms"
LAST_SUCCESS_MS_KEY = "plan_index/meta/last_success_ms"
RECENT_ERRORS_KEY = "plan_index/meta/recent_errors"

# Round-3 addition: MCP-backed rebuild mutex.
# Holder format is `<hostname_hash[:8]>/<pid>`; tests assert this exact regex.
REBUILD_LOCK_HOLDER_KEY = "plan_index/meta/rebuild_lock/holder"
REBUILD_LOCK_ACQUIRED_KEY = "plan_index/meta/rebuild_lock/acquired_at_ms"
REBUILD_LOCK_TTL_SECONDS = 60
# Round-3 follow-up (Task 14.7): retain lock-history keys on stale takeover
# so observability can show "Cycle B took over from stale Cycle A at T".
REBUILD_LOCK_HISTORY_KEY_PREFIX = "plan_index/meta/rebuild_lock/history/"
REBUILD_LOCK_HISTORY_TTL_SECONDS = 7 * 86400
# Task 14.6: transient, per-attempt claim keys used to arbitrate concurrent
# acquisitions. Claim keys are unique (never overwritten) and are deleted as
# soon as arbitration resolves, so they never accumulate across cycles.
REBUILD_LOCK_CLAIM_KEY_PREFIX = "plan_index/meta/rebuild_lock/claim/"

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(?P<fm>.*?)\n---\s*(?:\n|$)", re.DOTALL)
_EXCLUDED_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "htmlcov",
        "dist",
        ".pytest_cache",
        ".archive",
        "archive",
        "backups",
        "coverage_report",
        "assets",
        # Non-plan top-level docs subdirs. The plan_index walker treats
        # any dir with >= 2 .md files that have valid ``status`` +
        # ``title`` frontmatter as a "store", which used to sweep in
        # ``docs/runbooks/`` (operational runbook docs whose frontmatter
        # uses ``role: runbook`` — a value outside plan_index's role
        # allowlist). Runbooks are not plans and should never be
        # ingested; add other non-plan top-level subdirs here as
        # they surface. See commit 2026-10-04 plan_index-runbook-fix.
        "runbooks",
    }
)
# The generated indexes. Both are rendered FROM the corpus, so neither
# may be part of it: a document that indexes itself is a document whose
# own row changes every time it is regenerated.
_EXCLUDED_FILE_NAMES: frozenset[str] = frozenset(
    {"PLAN_INDEX.md", "EXECUTION_INDEX.md"}
)

_logger = logging.getLogger(__name__)


def _hostname_hash() -> str:
    """Stable 8-hex-char identifier for this host (no PII leakage).

    Used to format the rebuild-lock holder key. Returns sha256(hostname)[:8].
    """
    return hashlib.sha256(socket.gethostname().encode("utf-8")).hexdigest()[:8]


def _lock_holder() -> str:
    """Return the canonical `hostname_hash[:8]/pid` lock-holder string."""
    return f"{_hostname_hash()}/{os.getpid()}"


class _LockStore(Protocol):
    """The MCP KV surface the rebuild lock needs. No compare-and-swap."""

    async def put(self, key: str, value: str, *, ttl: int | None = ...) -> None: ...
    async def get(self, key: str) -> str | None: ...
    async def list_prefix(self, prefix: str) -> list[tuple[str, str]]: ...
    async def delete(self, key: str) -> None: ...


def _new_claim_key() -> str:
    """Unique, time-ordered claim key for one acquisition attempt.

    The microsecond prefix makes claim keys sort in (approximate)
    acquisition order; the uuid4 suffix guarantees uniqueness so that two
    concurrent cycles can never overwrite each other's claim.
    """
    return f"{REBUILD_LOCK_CLAIM_KEY_PREFIX}{time.time_ns() // 1000:020d}-{uuid.uuid4().hex}"


def _claim_is_active(value: str, now_ms: int) -> bool:
    """True when a claim was written within the lock TTL window."""
    try:
        claimed_ms = int(value)
    except ValueError:
        return False
    return now_ms - claimed_ms < REBUILD_LOCK_TTL_SECONDS * 1000


async def _live_lock_holder(mcp: _LockStore, now_ms: int) -> tuple[str, int] | None:
    """Return `(holder, age_ms)` when a non-stale holder is published."""
    holder_raw = await mcp.get(REBUILD_LOCK_HOLDER_KEY)
    acquired_raw = await mcp.get(REBUILD_LOCK_ACQUIRED_KEY)
    if holder_raw is None or acquired_raw is None:
        return None
    try:
        acquired_ms = int(acquired_raw)
    except ValueError:
        return None
    age_ms = now_ms - acquired_ms
    if age_ms >= REBUILD_LOCK_TTL_SECONDS * 1000:
        return None
    return holder_raw, age_ms


async def _acquire_rebuild_lock(mcp: _LockStore, new_holder: str, now_ms: int) -> None:
    """Claim the rebuild lock, or raise `PlanRebuildLockedError`.

    A plain `get`-then-`put` on the holder key is a TOCTOU race: two
    concurrent cycles both read `holder is None`, both write their own
    holder, and neither sees the other. The MCP KV surface exposed to
    plan_index has no compare-and-swap, so acquisition is arbitrated with
    unique claim keys instead:

      1. Write a claim key that no other cycle can overwrite.
      2. List every claim; the lexicographically smallest *active* claim
         wins. Because claims are never overwritten, any cycle that lists
         after a rival's write is guaranteed to see that rival and defer.
      3. Re-read the holder key before publishing, to close the window
         where a rival won arbitration and published while we listed.
      4. Publish our holder, then drop our claim (in `finally`, on every
         path). From here on the holder key provides mutual exclusion, so
         claims never linger between cycles.
    """
    claim_key = _new_claim_key()
    await mcp.put(claim_key, str(now_ms), ttl=REBUILD_LOCK_TTL_SECONDS)
    try:
        pairs = await mcp.list_prefix(REBUILD_LOCK_CLAIM_KEY_PREFIX)
        active = sorted(k for k, v in pairs if _claim_is_active(v, now_ms))
        if active and active[0] != claim_key:
            raise PlanRebuildLockedError(active[0], 0)
        live = await _live_lock_holder(mcp, now_ms)
        if live is not None:
            raise PlanRebuildLockedError(*live)
        await mcp.put(REBUILD_LOCK_HOLDER_KEY, new_holder)
        await mcp.put(REBUILD_LOCK_ACQUIRED_KEY, str(now_ms))
    finally:
        await mcp.delete(claim_key)


@dataclass(frozen=True, slots=True)
class RebuildOutcome:
    success: int
    errors: int
    entities_count: int
    cycles_total: int
    successful_cycles_total: int
    errors_total: int
    last_rebuild_ms: int
    last_success_ms: int | None


def _parse_frontmatter(text: str) -> dict[str, Any]:
    """Parse the frontmatter block as YAML.

    Returns an empty dict when the document carries no frontmatter, when the
    frontmatter is not a mapping, or when the YAML does not parse.

    YAML, not a hand-rolled subset: the corpus declares block lists of
    mappings (``requirements:`` with ``id``/``title``/``implementation_repo``)
    and flow sequences (``blocks_on: []``), and the scalar-only parser this
    replaced read both as strings. It also let a requirement's ``title:``
    overwrite the document's own ``title:`` -- a silent corruption of a
    sibling key, which is how 38 plans came to be indexed under a
    requirement's title and how ``blocks_on: []`` came to be a blocker
    literally named ``[]``.

    PyYAML is already a direct dependency and ``mahavishnu.core.bootstrap``
    already imports it at module scope, which the MCP server imports, so the
    server process has paid for it before this module is loaded.

    ``yaml.safe_load`` over this corpus costs ~0.6s for 81 documents against
    a ~0.6s scan dominated by file I/O, and the rebuild cycle is periodic --
    not per-request -- so the C loader's ~20x advantage is not worth a
    non-obvious loader choice here.
    """
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}
    block = match.group("fm")
    try:
        parsed = yaml.safe_load(block)
    except yaml.YAMLError as exc:
        _logger.warning(
            "frontmatter is not valid YAML; falling back to the scalar parser: %s", exc
        )
        return _parse_frontmatter_scalars(block)
    if not isinstance(parsed, dict):
        return {}
    return parsed


def _parse_frontmatter_scalars(block: str) -> dict[str, Any]:
    """Parse a small `key: value` YAML subset -- the FALLBACK path.

    Used only when the frontmatter is not valid YAML. It cannot read block
    lists of mappings or flow sequences; it exists so a document with
    malformed YAML still lands in the index with its scalar fields intact
    instead of vanishing from it.

    Supports:
      - bare scalars: `key: value`
      - quoted scalars: `key: "value"` / `key: 'value'`
      - null scalars: `key: null` / `key: ~`
      - empty scalars: `key:` (treated as null)
      - block lists under a key: `key:` followed by indented `- item` lines
    """
    lines = block.splitlines()
    out: dict[str, Any] = {}
    i = 0
    while i < len(lines):
        raw_line = lines[i]
        line = raw_line.strip()
        if not line or line.startswith("#"):
            i += 1
            continue
        if ":" not in line:
            i += 1
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if value in {"", "null", "~"}:
            # Empty / null scalar OR start of a block list. Look ahead to
            # the next non-blank line to decide.
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines):
                next_stripped = lines[j].strip()
                next_indented = lines[j].startswith((" ", "\t"))
                if next_indented and next_stripped.startswith("- "):
                    # Block list: collect items until the indentation level
                    # changes or the next top-level key.
                    items: list[str] = []
                    k = j
                    while k < len(lines):
                        candidate = lines[k]
                        cand_stripped = candidate.strip()
                        if not cand_stripped:
                            k += 1
                            continue
                        if not candidate.startswith((" ", "\t")):
                            break
                        if cand_stripped.startswith("- "):
                            items.append(
                                cand_stripped[2:].strip().strip('"').strip("'")
                            )
                            k += 1
                            continue
                        # Indented but not a list item — bail out.
                        break
                    out[key] = items
                    i = k
                    continue
            # No list follows — treat as null scalar.
            out[key] = None if value in {"null", "~"} else ""
            i += 1
            continue
        out[key] = value.strip('"').strip("'")
        i += 1
    return out


def _coerce_date(value: Any) -> str:
    """Coerce a YAML-parsed date (datetime.date or str) to YYYY-MM-DD.

    Returns "" if the value is missing, unparsable, or empty.
    """
    if value is None or value == "" or value == "null" or value == "~":
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    import datetime as _dt

    if isinstance(value, _dt.date):
        return value.isoformat()
    if isinstance(value, str):
        return value
    return ""


def _coerce_str(value: Any) -> str:
    """Coerce a YAML scalar to a stripped string. Treats null/~ as ""."""
    if value is None or value == "" or value == "null" or value == "~":
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def _coerce_blocks_on(value: Any) -> list[str]:
    """Coerce frontmatter `blocks_on` to a list of plan_id strings."""
    if value is None or value == "" or value == "null" or value == "~":
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        # Comma-separated fallback for hand-written frontmatter.
        items = [part.strip() for part in value.split(",")]
        return [item for item in items if item]
    return []


def _optional_frontmatter_str(entry: dict[str, Any], key: str) -> str | None:
    """Return a declared, non-empty string field, or ``None``.

    A missing key, a non-string value, and a value that is empty after
    stripping all yield ``None``: the store carries VERIFIED facts only,
    and a placeholder is not a fact.
    """
    value = entry.get(key)
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _requirements_from_frontmatter(fm: dict[str, Any]) -> list[RequirementDict]:
    """Carry the requirements a plan declared, and only those.

    A requirement entry without a non-empty ``id`` is DROPPED, not carried:
    a requirement without an id cannot be traced, and
    ``scripts/audit_requirements.py`` would report it either way. Every
    other field is carried only when it is present and non-empty after
    stripping.

    A ``requirements:`` value that is not a list yields ``[]`` — never an
    exception. A malformed frontmatter degrades; it does not vanish.
    """
    raw = fm.get("requirements")
    if not isinstance(raw, list):
        return []
    out: list[RequirementDict] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        requirement_id = _optional_frontmatter_str(entry, "id")
        if requirement_id is None:
            continue
        requirement: RequirementDict = {"id": requirement_id}
        title = _optional_frontmatter_str(entry, "title")
        if title is not None:
            requirement["title"] = title
        description = _optional_frontmatter_str(entry, "description")
        if description is not None:
            requirement["description"] = description
        origin_plan = _optional_frontmatter_str(entry, "origin_plan")
        if origin_plan is not None:
            requirement["origin_plan"] = origin_plan
        implementation_repo = _optional_frontmatter_str(entry, "implementation_repo")
        if implementation_repo is not None:
            requirement["implementation_repo"] = implementation_repo
        file_ref = _optional_frontmatter_str(entry, "file")
        if file_ref is not None:
            requirement["file"] = file_ref
        anchor = _optional_frontmatter_str(entry, "anchor")
        if anchor is not None:
            requirement["anchor"] = anchor
        out.append(requirement)
    return out


def _related_plans_from_frontmatter(fm: dict[str, Any]) -> list[str]:
    """Carry the plan paths a plan declared as related.

    Only non-empty strings survive, stripped. A ``related_plans:`` value
    that is not a list yields ``[]`` — never an exception.
    """
    raw = fm.get("related_plans")
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for entry in raw:
        if not isinstance(entry, str):
            continue
        stripped = entry.strip()
        if stripped:
            out.append(stripped)
    return out


def _git_blob_shas(repo_root: Path) -> dict[str, str]:
    """Return ``{rel_path: blob_sha}`` for every file tracked at HEAD.

    ONE fork for the whole tree, not one per record. The per-record
    ``git rev-parse`` this replaces cost 60 forks per rebuild cycle, and
    that is not a cosmetic number: this module runs inside the MCP server,
    which forks. On macOS a fork taken while grpcio's threads are live
    produces a child that dies with SIGILL ("BUG IN CLIENT OF LIBDISPATCH:
    trying to lock recursively") — see
    ``docs/decisions/2026-11-16-no-grpc-in-forking-processes.md``. Every
    fork removed here is a crash removed.

    A path missing from the map (untracked, or staged-but-uncommitted)
    means "sha unknown" — the PlanRecord sha field is allowed to be any
    string, so consumers detect missing SHAs by length.
    """
    try:
        result = subprocess.run(
            ["git", "ls-tree", "-r", "--full-tree", "HEAD"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        return {}
    if result.returncode != 0:
        return {}
    shas: dict[str, str] = {}
    for line in result.stdout.splitlines():
        # "<mode> <type> <object> <path>" — the path may contain spaces, so
        # split at most three times and let the rest be the path.
        parts = line.split(maxsplit=3)
        if len(parts) != 4:
            continue
        _mode, obj_type, obj_name, path = parts
        if obj_type != "blob":
            continue
        if not re.match(r"^[0-9a-f]{40}$", obj_name):
            continue
        shas[path] = obj_name
    return shas


def _git_remote_url(repo_root: Path) -> str:
    """Return the repository's ``origin`` remote URL, or "" if unavailable.

    Used as the fallback ``repo`` for plan documents whose frontmatter does
    not declare one. Without it, ``normalize_repo_url`` rejects the empty
    URL and EVERY record fails to index — which is what an empty plan index
    with 60 errors looks like.
    """
    try:
        result = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


_IDENTITY = PlanIndexRebuilder()


def _derive_plan_id(repo: str, rel_path: str) -> PlanId:
    """Derive the repo-scoped plan id: sha256(normalized_repo + ":" + path)[:32].

    Delegates to ``PlanIndexRebuilder.derive_plan_id`` so the corpus feed and
    the store share ONE derivation. The previous ``plan-<path>`` slug was
    repo-relative, and it was not a legal store key: ``_validate_plan_id``
    requires 32 lowercase hex chars and ``store.list_all()`` skips any key
    containing "/". Every record the rebuild cycle wrote was therefore
    invisible to ``store.get()``, to ``store.list_all()``, and to
    ``mahavishnu_plan_list`` -- and two repos holding the same relative path
    minted the same id, which is the collision the repo-scoped derivation
    exists to prevent.
    """
    try:
        return _IDENTITY.derive_plan_id(repo, rel_path)
    except ValueError:
        # The repo URL could not be normalized -- a checkout with no git
        # remote. Fall back to a stable local identifier so the record stays
        # addressable instead of being dropped from the index entirely.
        return PlanId(hashlib.sha256(f"local:{rel_path}".encode()).hexdigest()[:32])


def _normalize_repo_url(repo: str) -> str:
    """Normalize a repo URL (strip trailing .git, lowercase host)."""
    if not repo:
        return repo
    url = repo.strip()
    url = url.removesuffix(".git")
    return url


def _is_store_directory(directory: Path) -> bool:
    """A directory is a 'store' if it has >= 2 .md files with valid frontmatter."""
    count = 0
    try:
        for md in directory.rglob("*.md"):
            if md.name in _EXCLUDED_FILE_NAMES:
                continue
            try:
                fm = _parse_frontmatter(md.read_text(errors="replace"))
            except OSError:
                continue
            if "status" in fm and "title" in fm:
                count += 1
                if count >= 2:
                    return True
    except OSError:
        return False
    return False


def _iter_plan_documents(repo_root: Path) -> Iterator[Path]:
    """Yield every candidate plan/spec document under ``repo_root``.

    Only ``docs/plans/`` and ``docs/specs/`` are walked -- the actual
    plan_index scope. System directories and excluded file names are
    skipped.
    """
    for name in ("plans", "specs"):
        plan_dir = repo_root / "docs" / name
        if not plan_dir.is_dir():
            continue
        for md in sorted(_iter_markdown(plan_dir)):
            if md.name in _EXCLUDED_FILE_NAMES:
                continue
            if any(
                part in _EXCLUDED_DIR_NAMES for part in md.relative_to(plan_dir).parts
            ):
                continue
            yield md


def _iter_markdown(root: Path) -> Iterator[Path]:
    """Every markdown file under *root*, pruning the excluded directories.

    ``rglob`` descends into a directory before the caller can filter it
    out, so an excluded tree is walked in full and only then thrown
    away. On this repository that is 269 files under a 105-level-deep
    ``.archive`` nest, read on every corpus walk for nothing.
    """
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in _EXCLUDED_DIR_NAMES]
        for name in sorted(filenames):
            if name.endswith(".md"):
                yield Path(dirpath) / name


def _resolve_dates(fm: dict[str, Any]) -> tuple[str, str]:
    """Resolve ``(date, last_reviewed)``, cross-falling-back on each other.

    Prefer ``last_reviewed`` if ``date`` is empty, and vice-versa.
    """
    date = _coerce_date(fm.get("date"))
    last_reviewed = _coerce_date(fm.get("last_reviewed"))
    if not date and last_reviewed:
        date = last_reviewed
    if not last_reviewed and date:
        last_reviewed = date
    return date, last_reviewed


def _resolve_superseded_by(fm: dict[str, Any]) -> str | None:
    """The supersession target, or ``None`` when the document has none.

    The literal strings ``"null"`` and ``"~"`` are treated as "no
    supersession" -- YAML's ``null`` reaches the frontmatter as a string
    here, and a plan that says ``superseded_by: null`` is not superseded.
    """
    raw = _coerce_str(fm.get("superseded_by"))
    if not raw or raw in {"null", "~"}:
        return None
    return raw


class _DefaultRepoResolver:
    """The repository's own remote URL, resolved on first use and cached.

    A plan document need not declare its own ``repo``: the index indexes
    THIS repository's plans, so the repository's own remote is the correct
    fallback. Without it the empty URL is rejected by
    ``normalize_repo_url`` and no record is ever indexed.

    Resolution is lazy on purpose -- the remote is consulted only when a
    candidate document actually needs the fallback, so a repository whose
    documents all declare their own ``repo`` never pays for the extra
    ``git remote`` fork.
    """

    def __init__(self, repo_root: Path) -> None:
        self._repo_root = repo_root
        self._resolved: str | None = None

    def __call__(self) -> str:
        if self._resolved is None:
            self._resolved = _normalize_repo_url(_git_remote_url(self._repo_root))
        return self._resolved


def _derive_title(text: str, *, fallback: str) -> str:
    """Derive a document's title the way the tracked plan index does.

    Mirrors ``scripts/regenerate_plan_index.py:_title_from_text``: the first
    level-1 heading in the document body, or the filename stem when the
    document has no H1.

    The two paths MUST agree. ``docs/plans/PLAN_INDEX.md`` and this live
    store are the same corpus read two ways, and a title that differs
    between them is the dual-track divergence that the YAML parser fix
    (commit d3b9a634d) closed for the other fields.

    The schema does not list ``title`` as a required key -- its required
    keys are ``status``, ``role``, ``date``, ``last_reviewed`` and
    ``topic``. Requiring one here made a plan with a perfectly valid
    frontmatter invisible to the store, and two of the fleet's largest
    open plans were invisible for exactly that reason.
    """
    body = text
    if text.startswith("---"):
        fence = text.find("\n---", 3)
        if fence != -1:
            body = text[fence + 4 :]
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()
    return fallback


def _build_record(
    md: Path,
    repo_root: Path,
    blob_shas: dict[str, str],
    accepted_statuses: frozenset[str],
    default_repo: Callable[[], str],
) -> PlanRecord | None:
    """Build the ``PlanRecord`` for one candidate document.

    Returns ``None`` when the document is skipped: unreadable, outside the
    repository, or carrying frontmatter whose ``status``/``title`` are
    missing or outside the accepted vocabulary. The frozen dataclass's
    ``__post_init__`` would otherwise raise ``ValueError``.
    """
    try:
        rel = md.relative_to(repo_root).as_posix()
    except ValueError:
        return None
    try:
        text = md.read_text(errors="replace")
    except OSError:
        return None
    fm = _parse_frontmatter(text)
    status = _coerce_str(fm.get("status"))
    # A missing ``title`` is NOT a reason to skip the document: the schema
    # never required one, and skipping on it made the fleet's two largest
    # open plans invisible to every reader of this store. The title is
    # derived from the document's own H1, exactly as the tracked plan index
    # derives it, so the two paths stay in step.
    title = _coerce_str(fm.get("title")) or _derive_title(
        text, fallback=md.stem.replace("-", " ").replace("_", " ")
    )
    if not status or status not in accepted_statuses:
        return None

    role = _coerce_str(fm.get("role")) or "implementation"
    kind = _coerce_str(fm.get("kind")).strip() or "plan"
    topic = _coerce_str(fm.get("topic"))
    date, last_reviewed = _resolve_dates(fm)
    blocks_on = _coerce_blocks_on(fm.get("blocks_on"))
    repo = _normalize_repo_url(_coerce_str(fm.get("repo"))) or default_repo()
    plan_id = _derive_plan_id(repo, rel)

    return PlanRecord(
        plan_id=plan_id,
        path=rel,
        title=title,
        status=status,  # ty: ignore[invalid-argument-type]
        role=role,  # ty: ignore[invalid-argument-type]
        topic=topic,
        date=date,
        last_reviewed=last_reviewed,
        superseded_by=_resolve_superseded_by(fm),
        blocks_on=blocks_on,  # ty: ignore[invalid-argument-type]
        sha=blob_shas.get(rel, ""),
        repo=repo,
        lifecycle_state=None,
        requirements=_requirements_from_frontmatter(fm),
        related_plans=_related_plans_from_frontmatter(fm),
        kind=kind,
        updated_at_ms=int(datetime.now(tz=UTC).timestamp() * 1000),
    )


def discover_records(repo_root: Path) -> list[PlanRecord]:
    """Walk ``docs/plans/`` and ``docs/specs/`` under ``repo_root``,
    parse frontmatter, return records.

    Importable so the CLI orchestrator (Task 15) can reuse this.
    Mirrors ``scripts/regenerate_plan_index.py`` Phase A — auto-discover
    plans and specs (skipping system dirs), parse each .md file's
    frontmatter, return a ``PlanRecord`` per file with ALL 14 fields
    populated.

    Scope: only ``docs/plans/`` and ``docs/specs/`` are walked. The
    earlier "walk the whole repo, treat any 2-md-file dir with valid
    frontmatter as a store" approach swept in runbooks, audits, ADRs,
    and decisions — all of which have frontmatter but use ``role``
    values outside the plan_index allowlist. Scoping to the two real
    plan/spec directories closes that footgun.

    Defaults for fields missing from frontmatter:
      - role: "implementation" (most plans are implementation specs)
      - topic: "" (no vocabulary)
      - date: falls back to last_reviewed, then ""
      - last_reviewed: falls back to date, then ""
      - superseded_by: None (the literal string "null" or "~" is treated as None)
      - blocks_on: [] (empty list)
      - sha: the committed blob sha for `<rel>` if available, else "" (signals "unknown")
      - lifecycle_state: None (no frontmatter source; status is the surface)
      - updated_at_ms: int(datetime.now(tz=UTC).timestamp() * 1000)

    A file whose status is not in PlanRecord's accepted vocabulary is skipped
    (the frozen dataclass's __post_init__ would otherwise raise ValueError).
    """
    repo_root = Path(repo_root).resolve()
    if not repo_root.is_dir():
        return []

    accepted_statuses = frozenset({"draft", "active", "partial", "shipped", "complete"})

    # ONE fork for every blob SHA in the tree, and ONE for the remote URL.
    # Both were per-record before; see _git_blob_shas for why that matters.
    blob_shas = _git_blob_shas(repo_root)
    default_repo = _DefaultRepoResolver(repo_root)

    records: list[PlanRecord] = []
    for md in _iter_plan_documents(repo_root):
        record = _build_record(
            md,
            repo_root,
            blob_shas,
            accepted_statuses,
            default_repo,
        )
        if record is not None:
            records.append(record)
    return records


def _write_error_log(errors: list[Any]) -> None:
    """Append structured error lines to `errors.log`. Never raises."""
    if not errors:
        return
    try:
        path = errors_log_path()
        with path.open("a", encoding="utf-8") as fh:
            fh.writelines(
                json.dumps(
                    {
                        "ts_ms": int(datetime.now(tz=UTC).timestamp() * 1000),
                        "err": err,
                    }
                )
                + "\n"
                for err in errors
            )
    except OSError as exc:
        _logger.warning("could not write errors.log: %s", exc)


async def run_rebuild_cycle(
    store: PlanIndexStore,
    rebuilder: PlanIndexRebuilder,
    *,
    repo_root: Path | None = None,
) -> RebuildOutcome:
    """Run one rebuild cycle: scan, normalize, upsert, update counters.

    Steps:
      0. Acquire lock at plan_index/meta/rebuild_lock/{holder,acquired_at_ms}.
         Raise PlanRebuildLockedError if a non-stale holder is held.
      1. Call `discover_records(repo_root)` to get the list of records.
      2. For each record: normalize the repo URL, derive the plan_id,
         upsert to MCP via `rebuilder.upsert_all`.
      3. On failure, append to `recent_errors` (bounded at 20) and write
         a structured line to `errors.log`.
      4. Update all six meta keys including the explicit `entities_count`.
      5. Truncate `recent_errors` to 20 entries.
      6. Release lock by deleting the holder key (always, in `finally`).
    """
    mcp = store._mcp

    # --- Lock acquisition (round-3 addition) ------------------------------
    holder_raw = await mcp.get(REBUILD_LOCK_HOLDER_KEY)
    acquired_raw = await mcp.get(REBUILD_LOCK_ACQUIRED_KEY)
    now_ms_for_lock = int(datetime.now(tz=UTC).timestamp() * 1000)
    new_holder = _lock_holder()

    if holder_raw is not None and acquired_raw is not None:
        acquired_ms = int(acquired_raw)
        age_ms = now_ms_for_lock - acquired_ms
        if age_ms < REBUILD_LOCK_TTL_SECONDS * 1000:
            # Lock is live — surface the conflict to the caller.
            raise PlanRebuildLockedError(holder_raw, age_ms)
        # Stale lock: log and take over (fall through to write our own).
        _logger.warning(
            "rebuild lock holder=%s is stale (age_ms=%d > ttl=%d); taking over",
            holder_raw,
            age_ms,
            REBUILD_LOCK_TTL_SECONDS * 1000,
        )
        # Retain provenance: write a history key with takeover context.
        # The finally block must NOT delete these history keys (only the
        # active holder), so observability can later surface who took over
        # from whom at what timestamp.
        history_key = f"{REBUILD_LOCK_HISTORY_KEY_PREFIX}{uuid.uuid4().hex}"
        await mcp.put(
            history_key,
            json.dumps(
                {
                    "previous_holder": holder_raw,
                    "took_over_at_ms": now_ms_for_lock,
                    "took_over_by": new_holder,
                }
            ),
            ttl=REBUILD_LOCK_HISTORY_TTL_SECONDS,
        )

    # Atomically claim the lock (Task 14.6). Replaces the previous
    # unconditional `put`, which let concurrent cycles clobber each other.
    await _acquire_rebuild_lock(mcp, new_holder, now_ms_for_lock)

    try:
        records: list[PlanRecord] = (
            discover_records(repo_root) if repo_root is not None else []
        )

        success, error_count, errors = await rebuilder.upsert_all(records, store)

        now_ms = int(datetime.now(tz=UTC).timestamp() * 1000)

        cycles_raw = await mcp.get(CYCLES_TOTAL_KEY)
        cycles_total = int(cycles_raw) + 1 if cycles_raw else 1
        await mcp.put(CYCLES_TOTAL_KEY, str(cycles_total))

        await mcp.put(ENTITIES_COUNT_KEY, str(success))

        if error_count == 0:
            success_raw = await mcp.get(SUCCESS_CYCLES_KEY)
            successful = int(success_raw) + 1 if success_raw else 1
            await mcp.put(SUCCESS_CYCLES_KEY, str(successful))
            await mcp.put(LAST_SUCCESS_MS_KEY, str(now_ms))
            last_success_ms: int | None = now_ms
        else:
            last_success_ms = None

        errors_total = error_count
        if error_count > 0:
            errors_raw = await mcp.get(ERRORS_TOTAL_KEY)
            errors_total = (int(errors_raw) if errors_raw else 0) + error_count
            await mcp.put(ERRORS_TOTAL_KEY, str(errors_total))

            recent_raw = await mcp.get(RECENT_ERRORS_KEY)
            recent: list[dict[str, Any]] = json.loads(recent_raw) if recent_raw else []
            for err in errors:
                recent.append(
                    {"ts_ms": now_ms, "op": "upsert", "err": "see ctx", "ctx": err}
                )
            recent = recent[-RECENT_ERRORS_MAX:]
            await mcp.put(
                RECENT_ERRORS_KEY,
                json.dumps(recent),
                ttl=RECENT_ERRORS_TTL_DAYS * 86400,
            )

            _write_error_log(errors)

        await mcp.put(LAST_REBUILD_MS_KEY, str(now_ms))

        from mahavishnu.plan_index.health import (
            PlanIndexFeedState,
            set_plan_index_feed_state,
        )

        feed = PlanIndexFeedState(
            entities_count=success,
            last_updated_timestamp=now_ms,
            errors_total=errors_total,
            cycles_total=cycles_total,
        )
        set_plan_index_feed_state(feed)

        return RebuildOutcome(
            success=success,
            errors=error_count,
            entities_count=success,
            cycles_total=cycles_total,
            successful_cycles_total=int(await mcp.get(SUCCESS_CYCLES_KEY) or "0"),
            errors_total=errors_total,
            last_rebuild_ms=now_ms,
            last_success_ms=last_success_ms,
        )
    finally:
        # Always release the lock, even on partial failure.
        try:
            await mcp.delete(REBUILD_LOCK_HOLDER_KEY)
        except Exception as release_exc:  # lock release is best-effort cleanup in finally; never mask original exception  # best-effort operation — broad catch is the documented contract  # noqa: BLE001, RUF100
            _logger.warning("could not release rebuild lock: %s", release_exc)
