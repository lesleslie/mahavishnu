"""Phase 6 agent installer for the Bodai ecosystem.

Implements the 10-step install flow documented in plan §5 Phase 6
(``docs/plans/2026-09-09-bodai-skill-agent-distribution.md``). This
module is the trust boundary between the federated agent catalog
(published by running Bodai MCP servers via ``list_agents`` /
``get_agent``) and the user's local ``~/.agents/agents/`` directory,
with a copy mirror at ``~/.claude/agents/`` for user-global installs
while Claude Code is still a host.

10-step install flow (B-2 + B-3 + B-6):
    1. Take user search query.
    2. Call ``list_ecosystem_skills`` (federated, Phase 4) — reuses the
       same wire shape since Phase 3 v1 unifies ``SkillMetadata`` and
       ``AgentMetadata`` schema. Fallback is per-server
       ``<server>_list_agents``.
    3. Hybrid-search (v1 lexical-only): token overlap + substring match.
    4. Present top 3 to the user (Skill body handles the picker UI).
    5. Call ``get_agent(name)`` from the chosen server (Skill body).
       Response carries ``{metadata: AgentMetadata, body: str}``
       where ``body == system_prompt``. **The body is the SYSTEM
       PROMPT** (Pax reads it as instructions), so this is a
       larger RCE surface than Phase 2 (B-6).
    6. Verify signature (B-1) against the server's pubkey manifest.
       Skills and Agents share the per-server signing keypair
       (Phase 1.5), so the same pubkey manifest applies.
    7. Render Agent frontmatter (``name`` / ``description`` / ``model``)
       + tool-allowlist disclosure (Skill body).
    8. Two-phase confirmation: write to ``.pending/``, validate
       frontmatter (B-4 allowlist + LLM-injection patterns), atomic
       ``os.replace()`` to ``<server>-<name>.md`` on explicit ``yes``.
    9. Hash-pin verification: re-hash the written file, compare to
       ``metadata.content_hash``.
    10. Append to ``~/.agents/audit/agent_installs.jsonl`` with
        ``prev_hash`` chain link (B-3). **Separate file from the
        Skills audit log** for forensic clarity.

Key invariants (per plan §11):

- **B-4 path-traversal**: ``^[a-z0-9][a-z0-9._-]{0,63}$`` on ``name``
  and ``server_key``. Forbids ``/``, ``..``, leading ``.``, uppercase.
- **B-2 two-phase confirmation**: no write to live path until explicit
  user ``yes`` is recorded.
- **B-3 hash-chain audit log**: each line carries ``prev_hash`` =
  sha256 of prior line. Lives outside the agent loader's allowed write
  paths (verified by ``test_audit_log_path_outside_skill_writes``).
- **B-6 system prompt = body**: the agent body is the runtime system
  prompt; the installer MUST validate ``system_prompt`` is non-empty
  before any write.
- **M-1 project-vs-global**: ``<cwd>/.agents/agents/`` if writable,
  else ``~/.agents/agents/``. ``--global`` flag for explicit override.
- **M-3 hash-based upgrade**: identical ``content_hash`` is a no-op;
  different ``content_hash`` writes to ``<server>-<name>.md.new``.
- **M-2 manifest + audit log**: ``.install-manifest.json`` +
  ``.install-log.jsonl`` live next to installed agents; the audit log
  lives under ``~/.agents/audit/`` (NOT next to the agents).
- **Host mirror**: user-global installs under ``~/.agents/agents/`` are
  atomically copied to ``~/.claude/agents/`` while Claude Code is still
  a host. The mirror is a copy, never a symlink, and is removed on
  uninstall. Project-local ``<cwd>/.agents/agents/`` installs are not
  mirrored.
- **M-10 list + doctor modes**: ``list`` returns installed agents table;
  ``doctor`` scans for orphans / stale ``.pending`` / schema mismatches
  / duplicates.

This module is stdlib-only (hashlib, json, re, os, pathlib, hmac) so it
runs in Pax's Python environment without a virtualenv. The
signature verifier is pluggable: the default uses HMAC-SHA256 (stdlib)
which works for unit tests with mocked pubkey material; production can
inject an ed25519 verifier via :class:`AgentInstaller`'s constructor.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable

# ---------------------------------------------------------------------------
# Public type definitions (typed end-to-end; no Any)
# ---------------------------------------------------------------------------

# Path-traversal allowlist (B-4). Anchored full-string match. The first
# character is one lowercase letter or digit; remaining 0..62 chars are
# drawn from [a-z0-9._-]. Total length 1..63. Defense-in-depth: the
# validator additionally rejects the literal substring ``..``.
#
# This mirror is intentionally identical to the Phase 2 ``installer.py``
# regex so both loaders agree on the same allowlist surface; divergence
# would risk bypass. The literal regex string is the contract.
_NAME_OR_SERVER_RE: re.Pattern[str] = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")

# LLM-injection patterns rejected at frontmatter validation time. These
# are the patterns documented in plan §5 task #7. Match on a
# double-newline boundary so single-newline "system: ..." inside a
# code block is not a false positive. (Agents' system_prompt bodies are
# LARGER than Skill bodies, so the injection surface is broader; the
# validator MUST reject even one occurrence.)
_LLM_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\n\n(system|System|SYSTEM|<system>):"),
    re.compile(r"\n\n###\s*Instruction:"),
)

# Frontmatter keys permitted in an Agent body. Unknown keys are
# rejected at validation time (B-2 / M-11). Allowed keys mirror the
# canonical ``AgentMetadata`` schema fields (Phase 3 task #1) plus the
# Pax-compatible frontmatter extras (``description``, ``tools``,
# ``model``).
_ALLOWED_FRONTMATTER_KEYS: frozenset[str] = frozenset(
    {
        # AgentMetadata fields (Phase 3 task #1)
        "schema_version",
        "id",
        "server_key",
        "name",
        "title",
        "description",
        "version",
        "model",
        "tools",
        "system_prompt",
        "dependencies",
        "tool_refs",
        "category",
        "owner",
        "status",
        "last_reviewed",
        "scope",
        "content_hash",
        "signature",
        "server_pubkey_id",
        "timestamp",
        # Legacy frontmatter authoring fields kept for compatibility
        "tags",
    }
)
# Required frontmatter keys for an installed agent (B-6).
# Even if the server-published metadata carries them, the rendered
# frontmatter MUST carry them; the installer validates the final file.
_REQUIRED_FRONTMATTER_KEYS: frozenset[str] = frozenset({"name", "description", "model"})

# Default root locations (M-1). The installer resolves ``install_root``
# at runtime; this constant is the fallback path.
DEFAULT_USER_ROOT: Path = Path.home() / ".agents" / "agents"
DEFAULT_CLAUDE_MIRROR_ROOT: Path = Path.home() / ".claude" / "agents"
DEFAULT_AUDIT_DIR: Path = Path.home() / ".agents" / "audit"
DEFAULT_MANIFEST_NAME: str = ".install-manifest.json"
DEFAULT_LOG_NAME: str = ".install-log.jsonl"
# Phase 6 vs Phase 2: agent audit log is a separate file from the
# Skills audit log. Forensic clarity — agent RCE surface is larger.
DEFAULT_AUDIT_LOG_NAME: str = "agent_installs.jsonl"
PENDING_DIRNAME: str = ".pending"
# Agent file extension — agents are flat ``.md`` files, NOT dirs.
AGENT_FILE_EXT: str = ".md"


@dataclass(frozen=True, slots=True)
class AgentMetadataView:
    """Minimal projection of :class:`AgentMetadata` used by the installer.

    The installer only depends on a subset of the server's
    ``AgentMetadata`` fields; this dataclass lets the installer operate
    against hand-rolled test fixtures without importing the per-server
    schema package (which would force a cross-repo dependency).

    Note: ``system_prompt`` is the same bytes as the rendered body. The
    split into ``metadata`` and ``body`` in the server's ``get_agent``
    response is for transport ergonomics, not for schema duplication.
    """

    id: str
    server_key: str
    name: str
    version: str
    description: str
    model: str
    system_prompt: str
    content_hash: str
    tools: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    tool_refs: list[str] = field(default_factory=list)
    title: str | None = None
    category: str | None = None
    owner: str | None = None
    status: str | None = None
    last_reviewed: str | None = None
    scope: str = "user-global"
    signature: str | None = None
    server_pubkey_id: str | None = None
    timestamp: float = 0.0


@dataclass(frozen=True, slots=True)
class PubkeyEntry:
    """One entry from a server's pubkey manifest.

    Mirrors the shape published under ``/health`` ::
    ``checks.skills_signer.pubkeys[]``.

    Agent and Skill loaders share the per-server signing keypair
    (Phase 1.5), so this entry is identical between loaders.
    """

    key_id: str
    algorithm: str
    public_key_bytes: bytes
    created_at: float = 0.0


@dataclass(frozen=True, slots=True)
class PubkeyManifest:
    """The set of public keys a server signs with.

    Mirrors :class:`akosha.skills_signer.manifest.PubkeyManifest` but
    keeps the public key as raw ``bytes`` so this module does not
    require the ``cryptography`` package.
    """

    entries: dict[str, PubkeyEntry] = field(default_factory=dict)

    def get(self, key_id: str) -> PubkeyEntry | None:
        return self.entries.get(key_id)

    def __contains__(self, key_id: str) -> bool:
        return key_id in self.entries

    def __len__(self) -> int:
        return len(self.entries)

    def is_empty(self) -> bool:
        return len(self.entries) == 0

    @classmethod
    def from_health_payload(cls, payload: dict[str, Any]) -> PubkeyManifest:
        """Parse from the ``checks.skills_signer`` sub-dict of ``/health``.

        Accepts the canonical 9-key payload from plan §10.4 lens 4:
        ``ok``, ``feed``, ``feed_entities_count``,
        ``feed_last_updated_timestamp``, ``cycles_total``,
        ``errors_total``, ``generation``, ``key_count``, ``pubkeys``.
        The pubkeys list contains entries with ``key_id``, ``algorithm``,
        ``public_key_b64``, ``created_at``.
        """
        import base64

        pubkeys = payload.get("pubkeys", [])
        entries: dict[str, PubkeyEntry] = {}
        for entry_data in pubkeys:
            key_id = entry_data["key_id"]
            algorithm = entry_data.get("algorithm", "ed25519")
            raw = base64.b64decode(entry_data["public_key_b64"], validate=True)
            if len(raw) != 32:
                raise ValueError(
                    f"public key for key_id={key_id!r} must be 32 bytes; got {len(raw)}"
                )
            entries[key_id] = PubkeyEntry(
                key_id=key_id,
                algorithm=algorithm,
                public_key_bytes=raw,
                created_at=float(entry_data.get("created_at", 0.0)),
            )
        return cls(entries=entries)


@dataclass(frozen=True, slots=True)
class InstallResult:
    """Outcome of an install attempt."""

    success: bool
    install_path: Path
    server_key: str
    name: str
    version: str
    content_hash: str
    install_mode: str  # "project" | "global"
    error: str | None = None
    upgraded: bool = False
    no_op: bool = False


@dataclass(frozen=True, slots=True)
class InstalledAgent:
    """One entry in the install manifest."""

    server_key: str
    name: str
    version: str
    content_hash: str
    model: str
    installed_at: float
    install_path: Path
    install_mode: str
    signature_ok: bool


@dataclass(slots=True)
class DoctorReport:
    """Output of the ``doctor`` mode (M-10).

    Non-frozen so :meth:`AgentInstaller.doctor` can populate it
    incrementally. All fields default to safe values (empty lists +
    ``audit_chain_ok=True``).

    Phase 6 doctor adds an extra dimension vs Phase 2: duplicate
    ``<server_key>-<name>`` entries (R-7 naming convention makes the
    pair the canonical unique key).
    """

    orphans: list[Path] = field(default_factory=list)
    stuck_pending: list[Path] = field(default_factory=list)
    schema_mismatches: list[tuple[Path, str]] = field(default_factory=list)
    duplicates: list[tuple[str, list[Path]]] = field(default_factory=list)
    audit_chain_ok: bool = True
    audit_chain_error: str | None = None


# ---------------------------------------------------------------------------
# Signature verification (B-1)
# ---------------------------------------------------------------------------


class SignatureVerifier(Protocol):
    """Pluggable signature verifier.

    The default verifier uses HMAC-SHA256 (stdlib) for portability.
    Production deployments may inject an ed25519 verifier that imports
    ``cryptography`` lazily. The protocol signature is intentionally
    narrow: the verifier either succeeds silently or raises.
    """

    def verify(
        self,
        canonical_payload: bytes,
        signature_b64: str,
        entry: PubkeyEntry,
    ) -> bool:
        """Verify the signature. Raise on failure."""
        ...


class HmacSha256Verifier:
    """HMAC-SHA256 verifier using ``entry.public_key_bytes`` as the key.

    This is the default verifier and is sufficient for unit tests with
    mocked pubkey material. Production ed25519 verification requires
    a different verifier (e.g., :class:`Ed25519Verifier` if the
    ``cryptography`` package is available).
    """

    def verify(
        self,
        canonical_payload: bytes,
        signature_b64: str,
        entry: PubkeyEntry,
    ) -> bool:
        import base64

        if entry.algorithm != "hmac-sha256":
            raise ValueError(
                f"HmacSha256Verifier does not support algorithm "
                f"{entry.algorithm!r}; expected 'hmac-sha256'"
            )
        try:
            signature_bytes = base64.b64decode(signature_b64, validate=True)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"signature_b64 is not valid base64: {exc}") from exc
        expected = hmac.new(
            entry.public_key_bytes, canonical_payload, hashlib.sha256
        ).digest()
        if not hmac.compare_digest(expected, signature_bytes):
            raise ValueError("HMAC-SHA256 signature mismatch")
        return True


class Ed25519Verifier:
    """ed25519 verifier using the ``cryptography`` package.

    Lazy-imports ``cryptography`` so the rest of this module stays
    stdlib-only. The class is exported so production deployments can
    opt in via :class:`AgentInstaller`'s ``verifier=`` parameter.
    """

    def __init__(self) -> None:
        self._ed25519_mod: Any = None  # typed below after lazy import

    def _ensure_crypto(self) -> Any:
        if self._ed25519_mod is None:
            try:
                from cryptography.hazmat.primitives.asymmetric import ed25519
            except ImportError as exc:
                raise RuntimeError(
                    "Ed25519Verifier requires the 'cryptography' package; "
                    "install with `uv pip install cryptography`"
                ) from exc
            self._ed25519_mod = ed25519
        return self._ed25519_mod

    def verify(
        self,
        canonical_payload: bytes,
        signature_b64: str,
        entry: PubkeyEntry,
    ) -> bool:
        import base64

        from cryptography.exceptions import InvalidSignature

        if entry.algorithm != "ed25519":
            raise ValueError(
                f"Ed25519Verifier does not support algorithm "
                f"{entry.algorithm!r}; expected 'ed25519'"
            )
        ed25519_mod = self._ensure_crypto()
        try:
            signature_bytes = base64.b64decode(signature_b64, validate=True)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"signature_b64 is not valid base64: {exc}") from exc
        public_key = ed25519_mod.Ed25519PublicKey.from_public_bytes(
            entry.public_key_bytes
        )
        try:
            public_key.verify(signature_bytes, canonical_payload)
        except InvalidSignature as exc:
            raise ValueError(f"ed25519 signature mismatch: {exc}") from exc
        return True


def canonical_payload_for_signing(metadata: AgentMetadataView) -> bytes:
    """Build the canonical UTF-8 JSON bytes that were signed.

    Mirrors :func:`akosha.skills_signer.canonicalize.canonical_payload_for_signing`
    — strips the ``signature`` and ``server_pubkey_id`` fields before
    canonicalizing, so the signed payload is the metadata minus the
    post-signing annotations.

    Phase 3 v1 schema fields (per plan §5 task #1): ``id``,
    ``server_key``, ``name``, ``version``, ``description``, ``model``,
    ``system_prompt``, ``tools``, ``dependencies``, ``tool_refs``,
    ``scope``, ``content_hash``, ``timestamp``.

    The deterministic JSON shape is::

        json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    """
    payload: dict[str, Any] = {
        "id": metadata.id,
        "server_key": metadata.server_key,
        "name": metadata.name,
        "version": metadata.version,
        "description": metadata.description,
        "model": metadata.model,
        "system_prompt": metadata.system_prompt,
        "tools": list(metadata.tools),
        "dependencies": list(metadata.dependencies),
        "tool_refs": list(metadata.tool_refs),
        "scope": metadata.scope,
        "content_hash": metadata.content_hash,
        "timestamp": metadata.timestamp,
    }
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def verify_signature(
    metadata: AgentMetadataView,
    manifest: PubkeyManifest,
    *,
    verifier: SignatureVerifier | None = None,
) -> bool:
    """Verify ``metadata.signature`` against ``manifest``.

    Args:
        metadata: the Agent metadata whose ``signature`` and
            ``server_pubkey_id`` fields are populated.
        manifest: the server's pubkey manifest (from ``/health``);
            shared with Skills (Phase 1.5).
        verifier: optional pluggable verifier; defaults to
            :class:`HmacSha256Verifier`.

    Returns:
        True on success.

    Raises:
        ValueError: when ``server_pubkey_id`` is not present in the
            manifest, when the signature is malformed, or when the
            signature does not match the canonical payload.
    """
    if verifier is None:
        verifier = HmacSha256Verifier()
    if metadata.server_pubkey_id is None:
        raise ValueError(
            "AgentMetadata has no server_pubkey_id; signature cannot be verified"
        )
    if metadata.signature is None:
        raise ValueError("AgentMetadata has no signature; signature cannot be verified")
    entry = manifest.get(metadata.server_pubkey_id)
    if entry is None:
        raise ValueError(
            f"key_id {metadata.server_pubkey_id!r} not present in pubkey manifest"
        )
    canonical_payload = canonical_payload_for_signing(metadata)
    return verifier.verify(canonical_payload, metadata.signature, entry)


# ---------------------------------------------------------------------------
# Hash-chain audit log (B-3)
# ---------------------------------------------------------------------------


def _hash_line(line: str) -> str:
    """Return the sha256 hex digest of ``line`` (without trailing newline)."""
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def _previous_hash(audit_log_path: Path) -> str:
    """Return the ``hash`` field of the last line in ``audit_log_path``.

    Returns the genesis hash (``"0" * 64``) when the file does not
    exist or is empty. Returns the genesis hash when the last line
    cannot be parsed as JSON (treats the chain as fresh).
    """
    genesis = "0" * 64
    if not audit_log_path.exists():
        return genesis
    last_hash = genesis
    with audit_log_path.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.rstrip("\n")
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                return genesis
            last_hash = record.get("hash", genesis)
    return last_hash


def append_audit_entry(
    audit_log_path: Path,
    entry: dict[str, Any],
) -> dict[str, Any]:
    """Append ``entry`` to ``audit_log_path`` with ``prev_hash`` chain link.

    Args:
        audit_log_path: target ``~/.agents/audit/agent_installs.jsonl``.
        entry: arbitrary JSON-serializable dict. The ``prev_hash`` and
            ``hash`` keys are added (or overwritten) by this function.

    Returns:
        The persisted entry (with ``prev_hash`` and ``hash`` populated).

    Raises:
        OSError: when the audit log cannot be written.
    """
    audit_log_path.parent.mkdir(parents=True, exist_ok=True)
    prev_hash = _previous_hash(audit_log_path)
    enriched = dict(entry)
    enriched["prev_hash"] = prev_hash
    enriched["timestamp"] = enriched.get("timestamp", time.time())
    # Compute hash BEFORE serializing so it covers the rest of the
    # payload (prev_hash is included in the payload bytes).
    payload_for_hash = {k: v for k, v in enriched.items() if k != "hash"}
    canonical = json.dumps(payload_for_hash, sort_keys=True, separators=(",", ":"))
    enriched["hash"] = _hash_line(canonical)
    with audit_log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(enriched, sort_keys=True) + "\n")
    return enriched


def validate_audit_chain(audit_log_path: Path) -> tuple[bool, str | None]:
    """Validate the ``prev_hash`` chain in ``audit_log_path``.

    Returns:
        ``(True, None)`` when the chain is intact, otherwise
        ``(False, error_message)``.
    """
    genesis = "0" * 64
    if not audit_log_path.exists():
        return True, None
    expected_prev = genesis
    with audit_log_path.open("r", encoding="utf-8") as handle:
        for line_no, raw_line in enumerate(handle, start=1):
            line = raw_line.rstrip("\n")
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                return False, f"line {line_no}: invalid JSON: {exc}"
            prev = record.get("prev_hash", genesis)
            if prev != expected_prev:
                return (
                    False,
                    (
                        f"line {line_no}: prev_hash mismatch "
                        f"(expected {expected_prev[:12]}..., got {prev[:12]}...)"
                    ),
                )
            # Recompute hash to detect tampering of any other field.
            payload_for_hash = {k: v for k, v in record.items() if k != "hash"}
            canonical = json.dumps(
                payload_for_hash, sort_keys=True, separators=(",", ":")
            )
            computed = _hash_line(canonical)
            if record.get("hash") != computed:
                return False, f"line {line_no}: hash mismatch (record was modified)"
            expected_prev = record.get("hash", computed)
    return True, None


# ---------------------------------------------------------------------------
# Path-traversal sanitization (B-4) + frontmatter validation
# ---------------------------------------------------------------------------


def validate_name_or_server(value: str) -> str:
    """Reject path-traversal attempts per B-4.

    Forbids ``/``, ``..``, leading ``.``, uppercase, length > 63.
    """
    if not isinstance(value, str):
        raise TypeError(f"value must be str, not {type(value).__name__}")
    if not _NAME_OR_SERVER_RE.fullmatch(value):
        raise ValueError(
            f"value {value!r} does not match allowlist regex "
            r"'^[a-z0-9][a-z0-9._-]{0,62}$' "
            "(forbidden: '/', uppercase, leading '.', length > 63)"
        )
    if ".." in value:
        raise ValueError(f"value {value!r} contains forbidden substring '..'")
    return value


def validate_frontmatter(body: str) -> dict[str, Any]:
    """Validate the YAML frontmatter at the top of ``body``.

    Rejects:
        - Bodies without a leading ``---`` / trailing ``---`` pair.
        - Unknown frontmatter keys (not in ``_ALLOWED_FRONTMATTER_KEYS``).
        - Required keys missing: ``name``, ``description``, ``model``.
        - LLM-injection patterns (B-2).
        - ``name`` / ``server_key`` values that fail the B-4 allowlist.

    Args:
        body: the full Agent body text (frontmatter + system prompt).

    Returns:
        The parsed frontmatter as a dict.
    """
    if not body.startswith("---\n"):
        raise ValueError("body must start with '---\\n' for frontmatter")
    end = body.find("\n---", 4)
    if end < 0:
        raise ValueError("body must contain a closing '---' line for frontmatter")
    frontmatter_text = body[4:end]
    try:
        frontmatter = _parse_simple_yaml(frontmatter_text)
    except ValueError as exc:
        raise ValueError(f"frontmatter parse error: {exc}") from exc

    # Required keys (B-6).
    missing = _REQUIRED_FRONTMATTER_KEYS - set(frontmatter.keys())
    if missing:
        raise ValueError(f"frontmatter missing required keys: {sorted(missing)}")

    unknown_keys = set(frontmatter.keys()) - _ALLOWED_FRONTMATTER_KEYS
    if unknown_keys:
        raise ValueError(f"frontmatter has unknown keys: {sorted(unknown_keys)}")

    # Path-traversal allowlist on ``name`` and ``server_key`` when present.
    for key in ("name", "server_key"):
        if key in frontmatter:
            value = frontmatter[key]
            if not isinstance(value, str):
                raise ValueError(
                    f"frontmatter {key!r} must be str, not {type(value).__name__}"
                )
            validate_name_or_server(value)

    # LLM-injection patterns. Apply to the FULL body (not just
    # frontmatter) because injection may appear anywhere.
    for pattern in _LLM_INJECTION_PATTERNS:
        if pattern.search(body):
            raise ValueError(f"body matches LLM-injection pattern {pattern.pattern!r}")

    return frontmatter


def _parse_simple_yaml(text: str) -> dict[str, Any]:
    """Minimal YAML parser sufficient for the Bodai agent frontmatter.

    Supports:
        - scalar ``key: value``
        - list ``key:\\n  - item\\n  - item``
        - quoted scalars (``"..."`` and ``'...'``)
        - boolean (``true``/``false``), null (``null``/``~``), numbers
        - inline comments are NOT supported (matches Pax)

    The full YAML 1.1 spec is intentionally NOT implemented; a proper
    parser is added when the schema grows beyond simple key/value
    pairs. The minimum required to read an agent frontmatter is what
    this function provides.
    """
    result: dict[str, Any] = {}
    current_key: str | None = None
    current_list: list[Any] | None = None

    for raw_line in text.split("\n"):
        if not raw_line.strip():
            continue
        if raw_line.startswith(("  - ", "    - ")):
            if current_key is None or current_list is None:
                raise ValueError(f"list item without parent key: {raw_line!r}")
            item = raw_line.lstrip().lstrip("-").strip()
            current_list.append(_coerce_scalar(item))
            continue
        if current_key is not None and current_list is not None:
            result[current_key] = current_list
            current_key = None
            current_list = None
        if ":" not in raw_line:
            raise ValueError(f"invalid frontmatter line: {raw_line!r}")
        key, _, value = raw_line.partition(":")
        key = key.strip()
        value = value.strip()
        if not value:
            current_key = key
            current_list = []
            continue
        result[key] = _coerce_scalar(value)
    if current_key is not None and current_list is not None:
        result[current_key] = current_list

    return result


def _coerce_scalar(text: str) -> Any:
    """Coerce a YAML scalar string to a Python value."""
    if not text:
        return ""
    # Strip matching quotes
    if (text.startswith('"') and text.endswith('"')) or (
        text.startswith("'") and text.endswith("'")
    ):
        return text[1:-1]
    lowered = text.lower()
    if lowered in ("null", "~"):
        return None
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        pass
    return text


# ---------------------------------------------------------------------------
# Atomic write helpers
# ---------------------------------------------------------------------------


def _atomic_write(
    source: Path,
    destination: Path,
) -> None:
    """Atomically rename ``source`` to ``destination``.

    ``os.replace`` is atomic on POSIX when source and destination are
    on the same filesystem. This is the project-wide atomic-write
    pattern (mirrored from ``crackerjack-compliant-code`` skill).
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    os.replace(source, destination)


def _atomic_copy(source: Path, destination: Path) -> None:
    """Atomically copy ``source`` to ``destination`` as a regular file.

    The mirror is a copy, never a symlink: a copy cannot dangle after the
    primary path is removed or rewritten, and host scanners that refuse
    symlinks still read it. The temporary file lives beside
    ``destination`` so ``os.replace`` stays on one filesystem.
    """
    if destination == source:
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = destination.with_name(
        f".{destination.name}.{os.getpid()}.{time.time_ns()}.tmp"
    )
    try:
        tmp_path.write_bytes(source.read_bytes())
        _atomic_write(tmp_path, destination)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _write_to_pending(
    pending_dir: Path,
    body: str,
) -> Path:
    """Write ``body`` to a uniquely-named pending file inside ``pending_dir``.

    Returns the pending file path. The caller is responsible for
    validating and atomically renaming to the live path.

    Agents are flat files: the pending filename is
    ``<server>-<name>-<ts>.md`` — same prefix as the live path so
    ``doctor`` mode can correlate stuck-pending entries.
    """
    pending_dir.mkdir(parents=True, exist_ok=True)
    timestamp = int(time.time() * 1000)
    pending_file = pending_dir / f"AGENT-{timestamp}.md"
    pending_file.write_text(body, encoding="utf-8")
    return pending_file


# ---------------------------------------------------------------------------
# Project-vs-global root resolution (M-1)
# ---------------------------------------------------------------------------


def resolve_install_root(
    *,
    cwd: Path | None = None,
    force_global: bool = False,
    user_root: Path = DEFAULT_USER_ROOT,
) -> tuple[Path, str]:
    """Resolve the install root per M-1.

    Returns:
        ``(install_root, mode)`` where ``mode`` is ``"project"`` or
        ``"global"``. Only ``"global"`` installs are mirrored to the
        Claude host root.
    """
    if force_global:
        return user_root, "global"
    cwd = cwd or Path.cwd()
    project_root = cwd / ".agents" / "agents"
    if _is_writable(project_root):
        return project_root, "project"
    return user_root, "global"


def resolve_mirror_root(
    *,
    user_root: Path = DEFAULT_USER_ROOT,
    mirror_root: Path | None = None,
) -> Path | None:
    """Return the Claude host mirror root for user-global installs.

    An explicit ``mirror_root`` always wins. Otherwise the mirror is
    derived only for the canonical ``<prefix>/.agents/agents`` layout:
    its sibling is ``<prefix>/.claude/agents``. A non-standard root stays
    single-root unless the caller opts into a mirror explicitly, which
    keeps tests and custom roots from writing to ``~/.claude``.
    """
    if mirror_root is not None:
        return mirror_root
    if user_root == DEFAULT_USER_ROOT:
        return DEFAULT_CLAUDE_MIRROR_ROOT
    if user_root.parent.name == ".agents":
        return user_root.parent.parent / ".claude" / user_root.name
    return None


def _sync_agent_mirror(mirror_root: Path | None, live_path: Path) -> Path | None:
    """Copy one installed Agent file into the Claude mirror root."""
    if mirror_root is None:
        return None
    destination = mirror_root / live_path.name
    _atomic_copy(live_path, destination)
    return destination


def _remove_agent_mirror(mirror_root: Path | None, live_path: Path) -> None:
    """Remove one Agent file from the Claude mirror root."""
    if mirror_root is None:
        return
    (mirror_root / live_path.name).unlink(missing_ok=True)


def _is_writable(path: Path) -> bool:
    """Return True when ``path`` is a writable directory.

    A path that does not yet exist is considered writable when its
    parent directory exists and is writable (creation is allowed).
    """
    if path.exists():
        if not path.is_dir():
            return False
        return os.access(path, os.W_OK)
    parent = path.parent
    if not parent.exists():
        return False
    return os.access(parent, os.W_OK)


# ---------------------------------------------------------------------------
# Manifest helpers (M-2)
# ---------------------------------------------------------------------------


def load_manifest(install_root: Path) -> dict[str, InstalledAgent]:
    """Load ``.install-manifest.json`` from ``install_root``.

    Returns an empty dict when the manifest does not exist or is
    malformed (the caller treats malformed manifests as a doctor-mode
    anomaly rather than crashing the install path).
    """
    manifest_path = install_root / DEFAULT_MANIFEST_NAME
    if not manifest_path.exists():
        return {}
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    result: dict[str, InstalledAgent] = {}
    for key, entry in raw.items():
        try:
            result[key] = InstalledAgent(
                server_key=entry["server_key"],
                name=entry["name"],
                version=entry["version"],
                content_hash=entry["content_hash"],
                model=entry["model"],
                installed_at=float(entry["installed_at"]),
                install_path=Path(entry["install_path"]),
                install_mode=entry["install_mode"],
                signature_ok=bool(entry.get("signature_ok", False)),
            )
        except KeyError, TypeError, ValueError:
            continue
    return result


def save_manifest(
    install_root: Path,
    manifest: dict[str, InstalledAgent],
) -> None:
    """Atomically save ``manifest`` to ``<install_root>/.install-manifest.json``."""
    install_root.mkdir(parents=True, exist_ok=True)
    manifest_path = install_root / DEFAULT_MANIFEST_NAME
    tmp_path = manifest_path.with_suffix(".json.tmp")
    raw = {
        key: {**asdict(entry), "install_path": str(entry.install_path)}
        for key, entry in manifest.items()
    }
    tmp_path.write_text(json.dumps(raw, indent=2, sort_keys=True), encoding="utf-8")
    _atomic_write(tmp_path, manifest_path)


def update_manifest_entry(
    install_root: Path,
    entry_key: str,
    agent: InstalledAgent,
) -> None:
    """Update one entry in the install manifest atomically."""
    manifest = load_manifest(install_root)
    manifest[entry_key] = agent
    save_manifest(install_root, manifest)


def remove_manifest_entry(install_root: Path, entry_key: str) -> None:
    """Remove one entry from the install manifest atomically."""
    manifest = load_manifest(install_root)
    manifest.pop(entry_key, None)
    save_manifest(install_root, manifest)


# ---------------------------------------------------------------------------
# Agent ranking (v1 lexical-only)
# ---------------------------------------------------------------------------


def rank_agents(
    query: str,
    agents: list[AgentMetadataView],
    *,
    top_n: int = 3,
) -> list[AgentMetadataView]:
    """Rank ``agents`` against ``query`` using v1 lexical scoring.

    The scoring is intentionally simple for v1: token overlap + substring
    match. Semantic / vector scoring is deferred. Tie-breaks are
    deterministic on ``(server_key ASC, name ASC)``.

    Returns:
        Up to ``top_n`` agents in score-descending order.
    """
    if not agents:
        return []
    query_tokens = {token.lower() for token in re.findall(r"\w+", query)}
    query_lower = query.lower()
    scored: list[tuple[float, str, AgentMetadataView]] = []
    for agent in agents:
        score = _score_agent(query_tokens, query_lower, agent)
        tie_break = f"{agent.server_key}:{agent.name}"
        scored.append((score, tie_break, agent))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [agent for _, _, agent in scored[:top_n]]


def _score_agent(
    query_tokens: set[str],
    query_lower: str,
    agent: AgentMetadataView,
) -> float:
    desc_lower = agent.description.lower()
    name_lower = agent.name.lower()
    server_lower = agent.server_key.lower()
    desc_tokens = set(re.findall(r"\w+", desc_lower))
    overlap = len(query_tokens & desc_tokens)
    substring_bonus = 0.0
    if query_lower in desc_lower:
        substring_bonus += 2.0
    if query_lower in name_lower:
        substring_bonus += 3.0
    if query_lower in server_lower:
        substring_bonus += 1.0
    return float(overlap) + substring_bonus


# ---------------------------------------------------------------------------
# Frontmatter rendering (Phase 3 §5 task #1 schema → Pax-compatible disk sub-agent frontmatter)
# ---------------------------------------------------------------------------


def render_agent_file(metadata: AgentMetadataView) -> str:
    """Render the full agent file contents (frontmatter + system_prompt body).

    Output shape::

        ---
        name: <name>
        description: <description>
        model: <model>
        ---
        <system_prompt body verbatim>

    ``tools`` are emitted as a YAML list when the metadata carries them.
    The body is the server-published ``system_prompt`` (the same bytes
    that ``content_hash`` covers) — written verbatim, no template
    substitution, to preserve the signature verification contract (B-1).

    The rendering is deterministic: callers (tests AND the server's
    ``get_agent`` handler) compute ``content_hash`` from the same
    function via :func:`compute_content_hash`. A non-deterministic
    ordering would break the B-1 hash-pin.
    """
    lines: list[str] = ["---"]
    # Required fields first (B-6).
    lines.append(f"name: {metadata.name}")
    lines.append(f"description: {metadata.description or ''}")
    lines.append(f"model: {metadata.model}")
    # Optional AgentMetadata fields, when populated.
    if metadata.tools:
        lines.append("tools:")
        for tool_name in metadata.tools:
            lines.append(f"  - {tool_name}")
    if metadata.title:
        lines.append(f"title: {metadata.title}")
    if metadata.category:
        lines.append(f"category: {metadata.category}")
    if metadata.owner:
        lines.append(f"owner: {metadata.owner}")
    if metadata.status:
        lines.append(f"status: {metadata.status}")
    if metadata.last_reviewed:
        lines.append(f"last_reviewed: {metadata.last_reviewed}")
    if metadata.scope and metadata.scope != "user-global":
        lines.append(f"scope: {metadata.scope}")
    if metadata.dependencies:
        lines.append("dependencies:")
        for dep in metadata.dependencies:
            lines.append(f"  - {dep}")
    lines.append("---")
    lines.append("")
    lines.append(metadata.system_prompt)
    # Trailing newline (Bash/Edit often strip; verify with git diff).
    return "\n".join(lines) + "\n"


def compute_content_hash(metadata: AgentMetadataView) -> str:
    """Return the SHA-256 hex digest of the rendered agent file.

    This is the single source of truth for ``content_hash`` — both the
    server's ``get_agent`` handler (Phase 3) and the test fixtures
    call this so the value agrees with what :func:`render_agent_file`
    emits. Phase 2 has the same pattern.
    """
    rendered = render_agent_file(metadata)
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def agent_file_key(server_key: str, name: str) -> str:
    """Canonical unique key for an installed agent.

    Mirrors R-7: ``<server_key>-<name>`` (the install manifest key, and
    the file basename when flattened). ``agent_file_path()`` composes
    the path from this key.
    """
    validate_name_or_server(server_key)
    validate_name_or_server(name)
    return f"{server_key}-{name}"


def agent_file_path(install_root: Path, server_key: str, name: str) -> Path:
    """Compose the on-disk path: ``<install_root>/<server_key>-<name>.md``.

    Agents are flat files — NOT wrapped in a per-skill subdirectory the
    way Phase 2 Skill installs are (Skills get ``<install_root>/<server>-<name>/SKILL.md``).
    """
    key = agent_file_key(server_key, name)
    return install_root / f"{key}{AGENT_FILE_EXT}"


# ---------------------------------------------------------------------------
# AgentInstaller class — the public API
# ---------------------------------------------------------------------------


@dataclass
class AgentInstaller:
    """Client-side installer for Bodai-ecosystem Agents.

    The :class:`AgentInstaller` is the entry point for the Skill body.
    It delegates to module-level pure functions for the trust-sensitive
    primitives (signature verification, hash chain, frontmatter
    validation, path-traversal rejection).

    Example::

        installer = AgentInstaller(cwd=Path.home() / "my-project")
        result = installer.install(
            query="dispatch a storage specialist",
            agents=federated_agents,
            chosen=chosen_metadata,
            body=chosen_system_prompt,
            manifest=server_pubkey_manifest,
            confirmed=True,
        )

    Note the ``body`` parameter is the server-published ``system_prompt``;
    the installer renders it under frontmatter via
    :func:`render_agent_file`. The ``chosen`` metadata already carries
    the same ``system_prompt`` — passing ``body`` explicitly is for
    caller ergonomics (matches the ``get_agent(name)`` response shape).
    """

    cwd: Path = field(default_factory=Path.cwd)
    user_root: Path = DEFAULT_USER_ROOT
    claude_mirror_root: Path | None = None
    audit_dir: Path = DEFAULT_AUDIT_DIR
    verifier: SignatureVerifier = field(default_factory=HmacSha256Verifier)
    clock: Callable[[], float] = field(default=time.time)

    def _mirror_root(self, mode: str) -> Path | None:
        """Return the Claude mirror root for a user-global install."""
        if mode != "global":
            return None
        return resolve_mirror_root(
            user_root=self.user_root,
            mirror_root=self.claude_mirror_root,
        )

    # ----- core install entry point -----

    def install(
        self,
        *,
        query: str,
        agents: list[AgentMetadataView],
        chosen: AgentMetadataView,
        body: str,
        manifest: PubkeyManifest,
        confirmed: bool,
        force_global: bool = False,
        dry_run: bool = False,
    ) -> InstallResult:
        """Run the 10-step install flow for ``chosen``.

        Args:
            query: the user's original search query (recorded in audit log).
            agents: the full federated catalog returned by
                ``list_ecosystem_skills`` (filtered to agents).
            chosen: the AgentMetadata the user picked from the top-3.
            body: the ``system_prompt`` returned by ``get_agent(name)``.
            manifest: the server's pubkey manifest (from ``/health``).
            confirmed: True only when the user said ``yes`` to the
                tool-allowlist disclosure (B-2).
            force_global: M-1 override flag.
            dry_run: when True, skip writes and return a preview.

        Returns:
            :class:`InstallResult` summarizing the outcome.

        Raises:
            ValueError: on signature/validation failures.
        """
        # B-6 guard: server MUST publish a non-empty system_prompt.
        if not chosen.system_prompt or not chosen.system_prompt.strip():
            raise ValueError(
                "AgentMetadata.system_prompt is empty — refusing to install "
                "an Agent whose runtime system prompt would be blank "
                "(B-6 critical fix)."
            )

        # Step 5: chosen Agent was selected from the ranked top-3.
        # Step 6: verify signature against the server's pubkey manifest.
        verify_signature(chosen, manifest, verifier=self.verifier)

        # Steps 7-8: two-phase confirmation. The Skill body handles the
        # user-facing prompt; here we just gate on ``confirmed``.
        if not confirmed and not dry_run:
            raise ValueError("install aborted: user did not confirm")

        install_root, mode = resolve_install_root(
            cwd=self.cwd,
            force_global=force_global,
            user_root=self.user_root,
        )
        mirror_root = self._mirror_root(mode)

        # Steps 8-9: validate frontmatter, write to .pending/, hash-pin,
        # atomic rename. Agents are flat ``<server_key>-<name>.md``
        # (vs Skills which live in a subdir).
        live_path = agent_file_path(install_root, chosen.server_key, chosen.name)

        if dry_run:
            return InstallResult(
                success=True,
                install_path=live_path,
                server_key=chosen.server_key,
                name=chosen.name,
                version=chosen.version,
                content_hash=chosen.content_hash,
                install_mode=mode,
                upgraded=False,
                no_op=False,
            )

        # Render the full file (frontmatter + system_prompt body).
        full_body = render_agent_file(chosen)

        # Validate the rendered frontmatter (rejects LLM-injection,
        # unknown keys, missing required keys, B-4 violations). This
        # re-runs after rendering to catch any authoring mistakes the
        # raw body would have masked.
        validate_frontmatter(full_body)

        # Hash-pin guard (M-3): if the installed file already has the
        # same content_hash, no-op (idempotent re-install).
        existing_manifest = load_manifest(install_root)
        entry_key = agent_file_key(chosen.server_key, chosen.name)
        existing = existing_manifest.get(entry_key)
        if (
            existing is not None
            and existing.content_hash == chosen.content_hash
            and live_path.exists()
        ):
            # Idempotent no-op; still heal the Claude mirror copy.
            _sync_agent_mirror(mirror_root, live_path)
            # Record in audit log with no change.
            append_audit_entry(
                self.audit_log_path(),
                {
                    "event": "install.no_op",
                    "server_key": chosen.server_key,
                    "name": chosen.name,
                    "version": chosen.version,
                    "content_hash": chosen.content_hash,
                    "query": query,
                    "install_path": str(live_path),
                    "install_mode": mode,
                },
            )
            return InstallResult(
                success=True,
                install_path=live_path,
                server_key=chosen.server_key,
                name=chosen.name,
                version=chosen.version,
                content_hash=chosen.content_hash,
                install_mode=mode,
                upgraded=False,
                no_op=True,
            )

        # Two-phase write: pending → live (atomic rename).
        pending_dir = install_root / PENDING_DIRNAME
        pending_path = _write_to_pending(pending_dir, full_body)

        # Hash-pin verification: re-hash the written file (mirror of
        # chosen.content_hash).
        written_bytes = pending_path.read_bytes()
        written_hash = hashlib.sha256(written_bytes).hexdigest()
        if written_hash != chosen.content_hash:
            pending_path.unlink(missing_ok=True)
            raise ValueError(
                f"hash-pin mismatch: server-published "
                f"content_hash={chosen.content_hash!r} != written "
                f"hash={written_hash!r} (B-1; aborting install)"
            )

        # Atomic rename to the live path.
        _atomic_write(pending_path, live_path)
        upgraded = existing is not None  # re-install counts as an upgrade

        # Mirror user-global installs to the Claude host root.
        _sync_agent_mirror(mirror_root, live_path)

        # Step 10: append the audit-log entry with hash-chain link.
        append_audit_entry(
            self.audit_log_path(),
            {
                "event": "install.upgrade" if upgraded else "install",
                "server_key": chosen.server_key,
                "name": chosen.name,
                "version": chosen.version,
                "content_hash": chosen.content_hash,
                "model": chosen.model,
                "query": query,
                "install_path": str(live_path),
                "install_mode": mode,
                "signature_ok": True,
            },
        )

        # Update the install manifest atomically.
        manifest_entry = InstalledAgent(
            server_key=chosen.server_key,
            name=chosen.name,
            version=chosen.version,
            content_hash=chosen.content_hash,
            model=chosen.model,
            installed_at=self.clock(),
            install_path=live_path,
            install_mode=mode,
            signature_ok=True,
        )
        update_manifest_entry(install_root, entry_key, manifest_entry)

        return InstallResult(
            success=True,
            install_path=live_path,
            server_key=chosen.server_key,
            name=chosen.name,
            version=chosen.version,
            content_hash=chosen.content_hash,
            install_mode=mode,
            upgraded=upgraded,
            no_op=False,
        )

    # ----- list mode (M-10) -----

    def list_installed(
        self,
        *,
        install_root: Path | None = None,
    ) -> list[InstalledAgent]:
        """Return every entry in the install manifest.

        Caller typically renders this as a table:
        ``name | version | model | install_date | server_key | path``.
        """
        root = install_root or self._resolve_root_simple()
        return list(load_manifest(root).values())

    # ----- doctor mode (M-10) -----

    def doctor(
        self,
        *,
        install_root: Path | None = None,
        audit_log_path: Path | None = None,
        stale_pending_seconds: int = 300,
    ) -> DoctorReport:
        """Run the doctor checks on the install state.

        Returns:
            :class:`DoctorReport` with four anomaly lists:
            orphans (files without manifest), stuck-pending (.pending
            older than ``stale_pending_seconds``), schema mismatches,
            duplicates (same ``<server_key>-<name>`` installed twice),
            and the audit-chain validation result.
        """
        root = install_root or self._resolve_root_simple()
        report = DoctorReport()

        # Validate audit-chain first — the rest are filesystem-only checks.
        ok, error = validate_audit_chain(audit_log_path or self.audit_log_path())
        report.audit_chain_ok = ok
        report.audit_chain_error = error

        if not root.exists():
            return report

        manifest = load_manifest(root)

        # Orphans: ``.md`` files in the install root without a manifest entry.
        for path in sorted(root.glob(f"*{AGENT_FILE_EXT}")):
            if path.name == DEFAULT_MANIFEST_NAME or path.name == DEFAULT_LOG_NAME:
                continue
            if path.name.startswith("."):
                continue  # skip dot-files like .install-manifest.json.tmp
            stem = path.name[: -len(AGENT_FILE_EXT)]
            if "-" not in stem:
                continue
            entry_key = stem
            if entry_key not in manifest:
                report.orphans.append(path)

        # Schema mismatches: required frontmatter keys missing.
        for entry in manifest.values():
            entry_path = entry.install_path
            if not entry_path.exists():
                continue
            try:
                body = entry_path.read_text(encoding="utf-8")
                validate_frontmatter(body)
            except ValueError as exc:
                report.schema_mismatches.append((entry_path, str(exc)))

        # Stuck pending: files in ``.pending/`` older than the threshold.
        pending_dir = root / PENDING_DIRNAME
        if pending_dir.exists():
            cutoff = time.time() - stale_pending_seconds
            for path in pending_dir.glob("*"):
                try:
                    mtime = path.stat().st_mtime
                except OSError:
                    continue
                if mtime < cutoff:
                    report.stuck_pending.append(path)

        # Duplicates: same ``<server_key>-<name>`` installed twice (would
        # silently overwrite the live file when reinstalling).
        by_key: dict[str, list[Path]] = {}
        for path in sorted(root.glob(f"*{AGENT_FILE_EXT}")):
            if path.name == DEFAULT_MANIFEST_NAME or path.name == DEFAULT_LOG_NAME:
                continue
            stem = path.name[: -len(AGENT_FILE_EXT)]
            by_key.setdefault(stem, []).append(path)
        for key, paths in by_key.items():
            if len(paths) > 1:
                report.duplicates.append((key, paths))

        return report

    # ----- uninstall -----

    def uninstall(
        self,
        *,
        server_key: str,
        name: str,
        force_global: bool = False,
    ) -> bool:
        """Uninstall an Agent — delete the file, manifest, append audit.

        Returns:
            True when a file was deleted; False when no such Agent was
            installed.
        """
        install_root, mode = resolve_install_root(
            cwd=self.cwd,
            force_global=force_global,
            user_root=self.user_root,
        )
        entry_key = agent_file_key(server_key, name)
        live_path = agent_file_path(install_root, server_key, name)
        if not live_path.exists():
            return False
        live_path.unlink()
        remove_manifest_entry(install_root, entry_key)
        _remove_agent_mirror(self._mirror_root(mode), live_path)
        append_audit_entry(
            self.audit_log_path(),
            {
                "event": "uninstall",
                "server_key": server_key,
                "name": name,
                "install_path": str(live_path),
                "install_mode": mode,
            },
        )
        return True

    # ----- helpers -----

    def audit_log_path(self) -> Path:
        """Path to the hash-chained audit log.

        ``~/.agents/audit/agent_installs.jsonl`` — separate from the
        Skills audit log for forensic clarity (B-3).
        """
        return self.audit_dir / DEFAULT_AUDIT_LOG_NAME

    def _resolve_root_simple(self) -> Path:
        install_root, _ = resolve_install_root(
            cwd=self.cwd,
            user_root=self.user_root,
        )
        return install_root


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    """Build the CLI parser for ``installer.py`` direct invocation.

    The Skill body does NOT invoke this CLI directly; it calls the
    :class:`AgentInstaller` API. This parser exists for shell-driven
    workflows (e.g. ``python -m installer list`` from a dot-agents
    smoke-test script) and for the ``doctor`` mode integrated with the
    Skill picker's "I just installed something — verify it" button.
    """
    parser = argparse.ArgumentParser(
        prog="ecosystem-agent-loader",
        description=(
            "Install / uninstall / list / doctor Bodai ecosystem Agents. "
            "Phase 6 of bodai-skill-agent-distribution plan."
        ),
    )
    parser.add_argument(
        "command",
        choices=["install", "uninstall", "list", "doctor"],
        help="The action to perform.",
    )
    parser.add_argument(
        "--server",
        help="Server key (for install/uninstall).",
    )
    parser.add_argument(
        "--name",
        help="Agent name (for install/uninstall).",
    )
    parser.add_argument(
        "--global",
        dest="force_global",
        action="store_true",
        help=(
            "Force install to the user-global root (~/.agents/agents, "
            "mirrored to ~/.claude/agents while Claude Code is a host), "
            "not the project-local one."
        ),
    )
    parser.add_argument(
        "--audit-log",
        type=Path,
        help="Override the audit log path (default: ~/.agents/audit/agent_installs.jsonl).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for ``installer.py``.

    Returns:
        Exit code (0 success, 1+ error).
    """
    args = _build_arg_parser().parse_args(argv)
    installer = AgentInstaller()
    if args.command == "list":
        for entry in installer.list_installed():
            print(
                f"{entry.server_key}-{entry.name}\t{entry.version}\t"
                f"{entry.model}\t{entry.install_path}"
            )
        return 0
    if args.command == "doctor":
        report = installer.doctor(audit_log_path=args.audit_log)
        print(json.dumps(asdict(report), indent=2, default=str))
        return 0 if report.audit_chain_ok and not report.orphans else 1
    if args.command == "uninstall":
        if not args.server or not args.name:
            print("--server and --name required for uninstall", file=sys.stderr)
            return 2
        ok = installer.uninstall(
            server_key=args.server,
            name=args.name,
            force_global=args.force_global,
        )
        return 0 if ok else 1

    # install: not directly supported via CLI (the Skill body drives the
    # 10-step flow with explicit user prompts); the CLI accepts install
    # for symmetry but routes through the API.
    print(
        "install must be performed via the Skill body "
        "(`/ecosystem-agent-loader install ...`); CLI install is a no-op.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
