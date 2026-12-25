"""Phase 2 skill installer for the Bodai ecosystem.

Implements the 10-step install flow documented in plan §5
(``docs/plans/2026-09-09-bodai-skill-agent-distribution.md``). This module
is the trust boundary between the federated Skill catalog (published by
running Bodai MCP servers) and the user's local Skills directory.

10-step install flow (B-2 + B-3):
    1. Take user search query.
    2. Call ``list_ecosystem_skills`` (federated) or per-server
       ``list_skills`` (fallback) — handled by the Skill body; this
       module operates on the resulting ``list[SkillMetadata]``.
    3. Hybrid-search (v1 lexical-only): token overlap + substring match.
    4. Present top 3 to the user (Skill body handles the picker UI).
    5. Call ``get_skill(name)`` from the chosen server (Skill body).
    6. Verify signature (B-1) against the server's pubkey manifest.
    7. Render Skill + tool-allowlist disclosure (Skill body).
    8. Two-phase confirmation: write to ``.pending/``, validate
       frontmatter, atomic ``os.replace()`` to live path on explicit
       ``yes``.
    9. Hash-pin verification: re-hash the written file, compare to
       ``metadata.content_hash``.
    10. Append to audit log with ``prev_hash`` chain link (B-3).

Key invariants (per plan §11):

- **B-4 path-traversal**: ``^[a-z0-9][a-z0-9._-]{0,63}$`` on ``name``
  and ``server``. Forbids ``/``, ``..``, leading ``.``, uppercase.
- **B-2 two-phase confirmation**: no write to live path until explicit
  user ``yes`` is recorded.
- **B-3 hash-chain audit log**: each line carries ``prev_hash`` =
  sha256 of prior line. Lives outside the Skill loader's allowed write
  paths (verified by ``test_audit_log_path_outside_skill_writes``).
- **M-1 project-vs-global**: ``<cwd>/.agents/skills/`` if writable,
  else ``~/.agents/skills/``. ``--global`` flag for explicit override.
- **M-3 hash-based upgrade**: identical ``content_hash`` is a no-op;
  different ``content_hash`` writes to ``SKILL.md.new``.
- **M-2 manifest + audit log**: ``.install-manifest.json`` +
  ``.install-log.jsonl`` live next to installed skills; the audit log
  lives under ``~/.agents/audit/`` (NOT next to the Skills).
- **Host mirror**: user-global installs under ``~/.agents/skills/`` are
  atomically copied to ``~/.claude/skills/`` while Claude Code is still
  a host. The mirror is a copy, never a symlink, and is removed on
  uninstall. Project-local ``<cwd>/.agents/skills/`` installs are not
  mirrored.

This module is stdlib-only (hashlib, json, re, os, pathlib, hmac) so it
runs in Pax's Python environment without a virtualenv. The
signature verifier is pluggable: the default uses HMAC-SHA256 (stdlib)
which works for unit tests with mocked pubkey material; production can
inject an ed25519 verifier via :class:`SkillInstaller`'s constructor.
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
_NAME_OR_SERVER_RE: re.Pattern[str] = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")

# LLM-injection patterns rejected at frontmatter validation time. These
# are the patterns documented in plan §5 task #7. The regexes match on
# a double-newline boundary so that single-newline "system: ..." inside
# a code block is not a false positive.
_LLM_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\n\n(system|System|SYSTEM|<system>):"),
    re.compile(r"\n\n###\s*Instruction:"),
)

# Frontmatter keys permitted in a Skill body. Unknown keys are rejected
# at validation time (B-2 / M-11). Allowed keys mirror the canonical
# SkillMetadata schema fields plus the compatibility frontmatter extras
# (``description``, ``allowed-tools``).
_ALLOWED_FRONTMATTER_KEYS: frozenset[str] = frozenset(
    {
        "name",
        "description",
        "allowed-tools",
        "id",
        "server",
        "version",
        "tool_refs",
        "dependencies",
        "content_type",
        "content_hash",
        "body_size",
        "body_format",
        "allowed_tools",
        "signature",
        "server_pubkey_id",
        "timestamp",
        "schema_version",
        # Reserved for the Skill body's own authoring; allowed but
        # never validated against server metadata.
        "model",
        "tags",
    }
)

# Default root locations (M-1). The installer resolves ``install_root``
# at runtime; this constant is the fallback path.
DEFAULT_USER_ROOT: Path = Path.home() / ".agents" / "skills"
DEFAULT_CLAUDE_MIRROR_ROOT: Path = Path.home() / ".claude" / "skills"
DEFAULT_AUDIT_DIR: Path = Path.home() / ".agents" / "audit"
DEFAULT_MANIFEST_NAME: str = ".install-manifest.json"
DEFAULT_LOG_NAME: str = ".install-log.jsonl"
DEFAULT_AUDIT_LOG_NAME: str = "skill_installs.jsonl"
PENDING_DIRNAME: str = ".pending"


@dataclass(frozen=True, slots=True)
class SkillMetadataView:
    """Minimal projection of :class:`SkillMetadata` used by the installer.

    The installer only depends on a subset of the server's
    ``SkillMetadata`` fields; this dataclass lets the installer operate
    against hand-rolled test fixtures without importing the per-server
    schema package (which would force a cross-repo dependency).
    """

    id: str
    server: str
    name: str
    version: str
    description: str
    content_hash: str
    body_size: int
    tool_refs: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    allowed_tools: list[str] = field(default_factory=list)
    signature: str | None = None
    server_pubkey_id: str | None = None
    timestamp: float = 0.0


@dataclass(frozen=True, slots=True)
class PubkeyEntry:
    """One entry from a server's pubkey manifest.

    Mirrors the shape published under ``/health`` ::
    ``checks.skills_signer.pubkeys[]``.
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
    server: str
    name: str
    version: str
    content_hash: str
    install_mode: str  # "project" | "global"
    error: str | None = None
    upgraded: bool = False
    no_op: bool = False


@dataclass(frozen=True, slots=True)
class InstalledSkill:
    """One entry in the install manifest."""

    server: str
    name: str
    version: str
    content_hash: str
    installed_at: float
    install_path: Path
    install_mode: str
    signature_ok: bool


@dataclass(slots=True)
class DoctorReport:
    """Output of the ``doctor`` mode (M-10).

    Non-frozen so :meth:`SkillInstaller.doctor` can populate it
    incrementally. All fields default to safe values (empty lists +
    ``audit_chain_ok=True``).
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
    opt in via :class:`SkillInstaller`'s ``verifier=`` parameter.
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


def canonical_payload_for_signing(metadata: SkillMetadataView) -> bytes:
    """Build the canonical UTF-8 JSON bytes that were signed.

    Mirrors :func:`akosha.skills_signer.canonicalize.canonical_payload_for_signing`
    — strips the ``signature`` and ``server_pubkey_id`` fields before
    canonicalizing, so the signed payload is the metadata minus the
    post-signing annotations.

    The deterministic JSON shape is::

        json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    """
    payload: dict[str, Any] = {
        "id": metadata.id,
        "server": metadata.server,
        "name": metadata.name,
        "version": metadata.version,
        "description": metadata.description,
        "content_hash": metadata.content_hash,
        "body_size": metadata.body_size,
        "tool_refs": list(metadata.tool_refs),
        "dependencies": list(metadata.dependencies),
        "allowed_tools": list(metadata.allowed_tools),
        "timestamp": metadata.timestamp,
    }
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def verify_signature(
    metadata: SkillMetadataView,
    manifest: PubkeyManifest,
    *,
    verifier: SignatureVerifier | None = None,
) -> bool:
    """Verify ``metadata.signature`` against ``manifest``.

    Args:
        metadata: the Skill metadata whose ``signature`` and
            ``server_pubkey_id`` fields are populated.
        manifest: the server's pubkey manifest (from ``/health``).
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
            "SkillMetadata has no server_pubkey_id; signature cannot be verified"
        )
    if metadata.signature is None:
        raise ValueError("SkillMetadata has no signature; signature cannot be verified")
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
        audit_log_path: target ``~/.agents/audit/skill_installs.jsonl``.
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
        - LLM-injection patterns (B-2).
        - ``name`` / ``server`` values that fail the B-4 allowlist.

    Args:
        body: the full Skill body text.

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

    unknown_keys = set(frontmatter.keys()) - _ALLOWED_FRONTMATTER_KEYS
    if unknown_keys:
        raise ValueError(f"frontmatter has unknown keys: {sorted(unknown_keys)}")

    # Path-traversal allowlist on ``name`` and ``server`` when present.
    for key in ("name", "server"):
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
    """Minimal YAML parser sufficient for the Bodai Skill frontmatter.

    Supports:
        - scalar ``key: value``
        - list ``key:\\n  - item\\n  - item``
        - quoted scalars (``"..."`` and ``'...'``)
        - boolean (``true``/``false``), null (``null``/``~``), numbers
        - inline comments are NOT supported (matches Pax)

    The full YAML 1.1 spec is intentionally NOT implemented; a proper
    parser is added when the schema grows beyond simple key/value
    pairs. The minimum required to read a Skill frontmatter is what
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


def _write_to_pending(
    pending_dir: Path,
    body: str,
) -> Path:
    """Write ``body`` to a uniquely-named pending file inside ``pending_dir``.

    Returns the pending file path. The caller is responsible for
    validating and atomically renaming to the live path.
    """
    pending_dir.mkdir(parents=True, exist_ok=True)
    timestamp = int(time.time() * 1000)
    pending_file = pending_dir / f"SKILL-{timestamp}.md"
    pending_file.write_text(body, encoding="utf-8")
    return pending_file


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
    project_root = cwd / ".agents" / "skills"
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
    derived only for the canonical ``<prefix>/.agents/skills`` layout:
    its sibling is ``<prefix>/.claude/skills``. A non-standard root stays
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


def _sync_skill_mirror(
    mirror_root: Path | None,
    entry_key: str,
    live_dir: Path,
) -> Path | None:
    """Copy the installer-owned Skill files into the Claude mirror root.

    Copies only ``SKILL.md`` and the upgrade draft ``SKILL.md.new``; the
    ``.pending`` directory and operator extras are never mirrored. A
    symlink at the mirror entry is replaced by a real directory so the
    mirror stays a copy.
    """
    if mirror_root is None:
        return None
    mirror_dir = mirror_root / entry_key
    if mirror_dir.is_symlink():
        mirror_dir.unlink()
    source_live = live_dir / "SKILL.md"
    if source_live.exists():
        _atomic_copy(source_live, mirror_dir / "SKILL.md")
    source_new = live_dir / "SKILL.md.new"
    mirror_new = mirror_dir / "SKILL.md.new"
    if source_new.exists():
        _atomic_copy(source_new, mirror_new)
    else:
        mirror_new.unlink(missing_ok=True)
    mirrored_live = mirror_dir / "SKILL.md"
    return mirrored_live if mirrored_live.exists() else None


def _remove_skill_mirror(mirror_root: Path | None, entry_key: str) -> None:
    """Remove one mirrored Skill entry, never following a symlink.

    Removes the files the installer owns and then the directory only when
    it is empty, leaving any operator-owned extras in place.
    """
    if mirror_root is None:
        return
    mirror_dir = mirror_root / entry_key
    if mirror_dir.is_symlink():
        mirror_dir.unlink()
        return
    if not mirror_dir.exists():
        return
    for name in ("SKILL.md", "SKILL.md.new"):
        (mirror_dir / name).unlink(missing_ok=True)
    try:
        mirror_dir.rmdir()
    except OSError:
        # Operator-owned extras remain; the installer's copy is gone.
        pass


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


def load_manifest(install_root: Path) -> dict[str, InstalledSkill]:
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
    result: dict[str, InstalledSkill] = {}
    for key, entry in raw.items():
        try:
            result[key] = InstalledSkill(
                server=entry["server"],
                name=entry["name"],
                version=entry["version"],
                content_hash=entry["content_hash"],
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
    manifest: dict[str, InstalledSkill],
) -> None:
    """Atomically save ``manifest`` to ``install_root/.install-manifest.json``."""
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
    skill: InstalledSkill,
) -> None:
    """Update one entry in the install manifest atomically."""
    manifest = load_manifest(install_root)
    manifest[entry_key] = skill
    save_manifest(install_root, manifest)


def remove_manifest_entry(install_root: Path, entry_key: str) -> None:
    """Remove one entry from the install manifest atomically."""
    manifest = load_manifest(install_root)
    manifest.pop(entry_key, None)
    save_manifest(install_root, manifest)


# ---------------------------------------------------------------------------
# Skill ranking (v1 lexical-only)
# ---------------------------------------------------------------------------


def rank_skills(
    query: str,
    skills: list[SkillMetadataView],
    *,
    top_n: int = 3,
) -> list[SkillMetadataView]:
    """Rank ``skills`` against ``query`` using v1 lexical scoring.

    The scoring is intentionally simple for v1: token overlap + substring
    match. Semantic / vector scoring is deferred. Tie-breaks are
    deterministic on ``(server ASC, name ASC)`` per plan §5 task #7.

    Returns:
        Up to ``top_n`` skills in score-descending order.
    """
    if not skills:
        return []
    query_tokens = {token.lower() for token in re.findall(r"\w+", query)}
    query_lower = query.lower()
    scored: list[tuple[float, str, SkillMetadataView]] = []
    for skill in skills:
        score = _score_skill(query_tokens, query_lower, skill)
        tie_break = f"{skill.server}:{skill.name}"
        scored.append((score, tie_break, skill))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [skill for _, _, skill in scored[:top_n]]


def _score_skill(
    query_tokens: set[str],
    query_lower: str,
    skill: SkillMetadataView,
) -> float:
    desc_lower = skill.description.lower()
    name_lower = skill.name.lower()
    server_lower = skill.server.lower()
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
# SkillInstaller class — the public API
# ---------------------------------------------------------------------------


@dataclass
class SkillInstaller:
    """Client-side installer for Bodai-ecosystem Skills.

    The :class:`SkillInstaller` is the entry point for the Skill body.
    It delegates to module-level pure functions for the trust-sensitive
    primitives (signature verification, hash chain, frontmatter
    validation, path-traversal rejection).

    Example::

        installer = SkillInstaller(cwd=Path.home() / "my-project")
        result = installer.install(
            query="search akosha for code patterns",
            skills=federated_skills,
            metadata=chosen_metadata,
            body=chosen_body,
            server_get_skill=lambda: (chosen_metadata, chosen_body),
            manifest=server_pubkey_manifest,
            confirmed=True,
        )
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
        skills: list[SkillMetadataView],
        chosen: SkillMetadataView,
        body: str,
        manifest: PubkeyManifest,
        confirmed: bool,
        force_global: bool = False,
        dry_run: bool = False,
    ) -> InstallResult:
        """Run the 10-step install flow for ``chosen``.

        Args:
            query: the user's original search query (recorded in audit log).
            skills: the full federated catalog returned by
                ``list_ecosystem_skills``.
            chosen: the SkillMetadata the user picked from the top-3.
            body: the Skill body returned by ``get_skill(name)``.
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
        # Step 5: chosen Skill was selected from the ranked top-3.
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

        # Steps 8-9: validate frontmatter, write to .pending/, hash-pin,
        # atomic rename.
        live_path = install_root / f"{chosen.server}-{chosen.name}" / "SKILL.md"
        live_path.parent.mkdir(parents=True, exist_ok=True)

        if dry_run:
            return InstallResult(
                success=True,
                install_path=live_path,
                server=chosen.server,
                name=chosen.name,
                version=chosen.version,
                content_hash=chosen.content_hash,
                install_mode=mode,
                upgraded=False,
                no_op=False,
            )

        # Validate frontmatter (rejects LLM-injection, unknown keys,
        # path-traversal on name/server).
        validate_frontmatter(body)

        # Hash-pin check before write.
        body_bytes = body.encode("utf-8")
        body_hash = hashlib.sha256(body_bytes).hexdigest()
        if body_hash != chosen.content_hash:
            raise ValueError(
                f"content_hash mismatch before write: server says "
                f"{chosen.content_hash!r}, body hashes to {body_hash!r}"
            )

        # Pending write → atomic rename.
        pending_root = install_root / PENDING_DIRNAME
        pending_file = _write_to_pending(pending_root, body)

        # Hash-pin verification after write (B-1).
        written_hash = hashlib.sha256(pending_file.read_bytes()).hexdigest()
        if written_hash != chosen.content_hash:
            pending_file.unlink(missing_ok=True)
            raise ValueError(
                f"content_hash mismatch after write: server says "
                f"{chosen.content_hash!r}, file hashes to {written_hash!r}"
            )

        # Idempotency / upgrade check (M-3).
        entry_key = f"{chosen.server}-{chosen.name}"
        existing = load_manifest(install_root).get(entry_key)
        upgraded = False
        no_op = False
        if existing is not None:
            if existing.content_hash == chosen.content_hash:
                # Idempotent re-install: clean up pending, no rename.
                pending_file.unlink(missing_ok=True)
                no_op = True
            else:
                # Different content_hash → upgrade path. Write to a
                # sibling ``SKILL.md.new`` so the user can diff.
                new_path = live_path.with_suffix(".md.new")
                new_path.parent.mkdir(parents=True, exist_ok=True)
                _atomic_write(pending_file, new_path)
                upgraded = True

        if not no_op and not upgraded:
            _atomic_write(pending_file, live_path)

        # Mirror user-global installs to the Claude host root. Also runs
        # on no-op/upgrade so an earlier install is healed into the mirror.
        _sync_skill_mirror(self._mirror_root(mode), entry_key, live_path.parent)

        # Step 10: manifest + audit log entry.
        installed_skill = InstalledSkill(
            server=chosen.server,
            name=chosen.name,
            version=chosen.version,
            content_hash=chosen.content_hash,
            installed_at=self.clock(),
            install_path=live_path,
            install_mode=mode,
            signature_ok=True,
        )
        update_manifest_entry(install_root, entry_key, installed_skill)

        audit_log_path = self.audit_dir / DEFAULT_AUDIT_LOG_NAME
        append_audit_entry(
            audit_log_path,
            {
                "event": "install",
                "skill_id": chosen.id,
                "server": chosen.server,
                "name": chosen.name,
                "version": chosen.version,
                "content_hash": chosen.content_hash,
                "install_path": str(live_path),
                "install_mode": mode,
                "query": query,
                "source_session_id": "",
            },
        )

        # Append-only install log (M-2). Not hash-chained.
        install_log = install_root / DEFAULT_LOG_NAME
        install_log.parent.mkdir(parents=True, exist_ok=True)
        with install_log.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "event": "install",
                        "skill_id": chosen.id,
                        "server": chosen.server,
                        "name": chosen.name,
                        "version": chosen.version,
                        "content_hash": chosen.content_hash,
                        "install_mode": mode,
                        "installed_at": installed_skill.installed_at,
                    },
                    sort_keys=True,
                )
                + "\n"
            )

        return InstallResult(
            success=True,
            install_path=live_path,
            server=chosen.server,
            name=chosen.name,
            version=chosen.version,
            content_hash=chosen.content_hash,
            install_mode=mode,
            upgraded=upgraded,
            no_op=no_op,
        )

    # ----- uninstall -----

    def uninstall(
        self,
        server: str,
        name: str,
        *,
        force_global: bool = False,
    ) -> bool:
        """Remove an installed Skill. Returns True on success."""
        validate_name_or_server(server)
        validate_name_or_server(name)
        install_root, mode = resolve_install_root(
            cwd=self.cwd,
            force_global=force_global,
            user_root=self.user_root,
        )
        skill_dir = install_root / f"{server}-{name}"
        if not skill_dir.exists():
            return False
        # Remove the SKILL.md and the containing directory.
        skill_md = skill_dir / "SKILL.md"
        skill_md.unlink(missing_ok=True)
        skill_dir.rmdir()
        remove_manifest_entry(install_root, f"{server}-{name}")
        _remove_skill_mirror(self._mirror_root(mode), f"{server}-{name}")

        audit_log_path = self.audit_dir / DEFAULT_AUDIT_LOG_NAME
        append_audit_entry(
            audit_log_path,
            {
                "event": "uninstall",
                "server": server,
                "name": name,
            },
        )

        install_log = install_root / DEFAULT_LOG_NAME
        install_log.parent.mkdir(parents=True, exist_ok=True)
        with install_log.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "event": "uninstall",
                        "server": server,
                        "name": name,
                        "removed_at": self.clock(),
                    },
                    sort_keys=True,
                )
                + "\n"
            )
        return True

    # ----- list installed -----

    def list_installed(
        self,
        *,
        force_global: bool = False,
    ) -> list[InstalledSkill]:
        """Return all installed Skills under the resolved root."""
        install_root, _mode = resolve_install_root(
            cwd=self.cwd,
            force_global=force_global,
            user_root=self.user_root,
        )
        return list(load_manifest(install_root).values())

    # ----- doctor mode (M-10) -----

    def doctor(
        self,
        *,
        force_global: bool = False,
    ) -> DoctorReport:
        """Inspect the install state and report anomalies."""
        install_root, _mode = resolve_install_root(
            cwd=self.cwd,
            force_global=force_global,
            user_root=self.user_root,
        )
        report = DoctorReport()

        # Orphans: SKILL.md files without a manifest entry.
        manifest = load_manifest(install_root)
        manifest_paths = {entry.install_path for entry in manifest.values()}
        for skill_dir in install_root.glob("*/SKILL.md"):
            if skill_dir not in manifest_paths:
                report.orphans.append(skill_dir)

        # Stuck pending: .pending files older than 5 minutes.
        pending_root = install_root / PENDING_DIRNAME
        if pending_root.exists():
            cutoff = self.clock() - 300  # 5 minutes
            for pending_file in pending_root.glob("SKILL-*.md"):
                try:
                    mtime = pending_file.stat().st_mtime
                except OSError:
                    continue
                if mtime < cutoff:
                    report.stuck_pending.append(pending_file)

        # Schema mismatches: SKILL.md files without the expected
        # frontmatter ``name``/``description`` keys.
        for skill_dir in install_root.glob("*/SKILL.md"):
            try:
                text = skill_dir.read_text(encoding="utf-8")
                validate_frontmatter(text)
            except (ValueError, OSError) as exc:
                report.schema_mismatches.append((skill_dir, str(exc)))

        # Duplicates: two installed Skills with the same <server>-<name>.
        keys: dict[str, list[Path]] = {}
        for entry_key, entry in manifest.items():
            keys.setdefault(entry_key, []).append(entry.install_path)
        for key, paths in keys.items():
            if len(paths) > 1:
                report.duplicates.append((key, paths))

        # Audit chain.
        audit_log_path = self.audit_dir / DEFAULT_AUDIT_LOG_NAME
        chain_ok, chain_err = validate_audit_chain(audit_log_path)
        report.audit_chain_ok = chain_ok
        report.audit_chain_error = chain_err

        return report


# ---------------------------------------------------------------------------
# CLI entry point (skill body invokes this directly)
# ---------------------------------------------------------------------------


def _build_argparser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="installer.py",
        description="Phase 2 ecosystem-skill-loader installer (CLI shim).",
    )
    parser.add_argument(
        "--query",
        required=True,
        help="User search query (recorded in audit log).",
    )
    parser.add_argument(
        "--server",
        required=True,
        help="Server key (e.g. 'akosha'). Validated against B-4 allowlist.",
    )
    parser.add_argument(
        "--name",
        required=True,
        help="Skill name. Validated against B-4 allowlist.",
    )
    parser.add_argument(
        "--body-file",
        type=Path,
        required=True,
        help="Path to a file containing the Skill body returned by get_skill().",
    )
    parser.add_argument(
        "--metadata-file",
        type=Path,
        required=True,
        help="Path to a file containing the SkillMetadata JSON.",
    )
    parser.add_argument(
        "--manifest-file",
        type=Path,
        required=True,
        help="Path to a file containing the server's pubkey manifest JSON.",
    )
    parser.add_argument(
        "--cwd",
        type=Path,
        default=Path.cwd(),
        help="Working directory for project-vs-global resolution (M-1).",
    )
    parser.add_argument(
        "--user-root",
        type=Path,
        default=DEFAULT_USER_ROOT,
        help=(
            "User-global Skills root (default ~/.agents/skills). "
            "User-global installs are also copied to the sibling "
            "~/.claude/skills mirror while Claude Code is a host."
        ),
    )
    parser.add_argument(
        "--audit-dir",
        type=Path,
        default=DEFAULT_AUDIT_DIR,
        help="Audit log directory (default ~/.agents/audit).",
    )
    parser.add_argument(
        "--global",
        dest="force_global",
        action="store_true",
        help="Force user-global install (M-1).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate but do not write.",
    )
    parser.add_argument(
        "--confirmed",
        action="store_true",
        help="Two-phase confirmation flag: only True when the user typed 'yes'.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_argparser()
    args = parser.parse_args(argv)

    validate_name_or_server(args.server)
    validate_name_or_server(args.name)

    try:
        metadata_raw = json.loads(args.metadata_file.read_text(encoding="utf-8"))
        manifest_raw = json.loads(args.manifest_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"installer: failed to load input files: {exc}", file=sys.stderr)
        return 2

    metadata = SkillMetadataView(
        id=metadata_raw["id"],
        server=metadata_raw["server"],
        name=metadata_raw["name"],
        version=metadata_raw["version"],
        description=metadata_raw.get("description", ""),
        content_hash=metadata_raw["content_hash"],
        body_size=int(metadata_raw["body_size"]),
        tool_refs=list(metadata_raw.get("tool_refs", [])),
        dependencies=list(metadata_raw.get("dependencies", [])),
        allowed_tools=list(metadata_raw.get("allowed_tools", [])),
        signature=metadata_raw.get("signature"),
        server_pubkey_id=metadata_raw.get("server_pubkey_id"),
        timestamp=float(metadata_raw.get("timestamp", 0.0)),
    )
    manifest = PubkeyManifest.from_health_payload(manifest_raw)

    body = args.body_file.read_text(encoding="utf-8")
    body_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    if body_hash != metadata.content_hash:
        print(
            f"installer: content_hash mismatch: server says "
            f"{metadata.content_hash!r}, body hashes to {body_hash!r}",
            file=sys.stderr,
        )
        return 3

    installer = SkillInstaller(
        cwd=args.cwd,
        user_root=args.user_root,
        audit_dir=args.audit_dir,
    )

    try:
        result = installer.install(
            query=args.query,
            skills=[metadata],
            chosen=metadata,
            body=body,
            manifest=manifest,
            confirmed=args.confirmed,
            force_global=args.force_global,
            dry_run=args.dry_run,
        )
    except (ValueError, TypeError) as exc:
        print(f"installer: {exc}", file=sys.stderr)
        return 1

    print(
        json.dumps(
            {
                "success": result.success,
                "install_path": str(result.install_path),
                "server": result.server,
                "name": result.name,
                "version": result.version,
                "install_mode": result.install_mode,
                "upgraded": result.upgraded,
                "no_op": result.no_op,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
