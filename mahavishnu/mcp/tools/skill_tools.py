"""Phase 1 server-published skills tools (Phase 1 of bodai-skill-agent-distribution).

Exposes the ``mcp__mahavishnu__mahavishnu_list_skills`` and
``mcp__mahavishnu__mahavishnu_get_skill`` tools that advertise the server-
defined skills to Phase 2's installer and the Claude Code picker. Skills
live as markdown bodies under
``mahavishnu/mcp/skills_catalog/<name>.md``; this module reads them at
request time and signs the metadata via the lifespan-owned
:class:`SkillsSigner`.

This module is a thin server-specific wrapper around
:func:`mcp_common.skills_tools.build_register_skills_tools`. The factory
owns the mechanism — the B-4 allowlist, the B-6 body normalization +
content-hash, the wire shape, the success/error envelope, and the
registration plumbing. Mahavishnu owns the policy: the catalog, where
bodies live, the tool name prefix (``"mahavishnu_"``), how the signer is
acquired (lifespan via ``signer_feed.get_signer_feed_state()``), and the
signing function (canonicalization via mahavishnu's local
``canonical_payload_for_signing``).

Security gates (per plan §11):

- **B-1** — every ``get_skill`` response carries an ed25519 signature
  over the canonicalized metadata (the Phase 2 installer verifies this
  before any write to ``~/.claude/skills/``).
- **B-4** — the path-traversal allowlist
  ``^[a-z0-9][a-z0-9._-]{0,62}$`` lives in
  ``mcp_common.canonical_schemas._validators.NAME_OR_SERVER_RE``; the
  factory enforces it at the API boundary. The per-server regex copy
  that used to live here is gone.
- **B-6** — ``content_hash`` is the lowercase hex SHA-256 of the
  stripped body bytes. The factory computes it from the body so clients
  can verify against the same canonical content.
- **B-7** — each tool call (including a rejected name, which the factory
  checks after invoking the hook) invokes ``on_call``, which bumps
  ``SignerFeedState.cycles_total`` via :meth:`record_cycle` so the four
  mandatory feed signals stay accurate.

Factory canonicalization notes (accepted differences from the old
hand-rolled implementation): ``body`` and ``content_hash`` cover the stripped
body (B-6), and a catalog entry without ``timestamp`` carries ``0.0``.

Non-goals:

- Body content is loaded at request time (L-6). No session-start
  pre-load.
- The 3 starter skills ship as static markdown files in
  ``skills_catalog/``; Phase 4's federation layer
  (``mcp__akosha__list_ecosystem_skills``) is what exposes them
  alongside the other 4 servers' catalogs.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp_common.skills_tools import build_register_skills_tools

if TYPE_CHECKING:
    from fastmcp import FastMCP
    from mcp_common.canonical_schemas.skill import SkillCanonicalSchema


# Catalog lives next to this module so deployment paths stay self-
# contained. The catalog is static — new skills are added by dropping a
# new ``.md`` file under ``skills_catalog/`` and adding an entry to
# ``_STATIC_SKILLS``.
_CATALOG_DIR = Path(__file__).parent.parent / "skills_catalog"


# Phase 1: 3 starter skills with real content. Each dict is the body's
# filename (relative to ``skills_catalog/``), the semantic version, the
# description that goes in both the picker description AND the canonical
# SkillCanonicalSchema, the list of MCP tool names the skill may invoke,
# and the dependency list (other skill names).
#
# Adding a new server-published skill: drop ``<name>.md`` under
# ``skills_catalog/`` AND add an entry below. The factory's catalog
# validation runs when register_skill_tools builds the registration —
# a missing file or duplicate name fails fast.
_STATIC_SKILLS: list[dict[str, Any]] = [
    {
        "name": "pool-route",
        "body_filename": "pool-route.md",
        "version": "1.0.0",
        "description": (
            "Use ONLY when the user explicitly types "
            "`/mahavishnu:pool-route` or selects this Skill from the "
            "picker to dispatch a single ad-hoc task through the "
            "Mahavishnu pool router. Do not auto-trigger. Routes through "
            "`mcp__mahavishnu__mahavishnu_pool_route_execute` with the "
            "`least_loaded` selector so the call lands on the worker "
            "pool with the most available capacity."
        ),
        "tool_refs": ["mcp__mahavishnu__mahavishnu_pool_route_execute"],
        "allowed_tools": [
            "mcp__mahavishnu__mahavishnu_pool_route_execute",
            "mcp__mahavishnu__mahavishnu_pool_health",
            "Read",
            "Bash(echo:*)",
        ],
        "dependencies": [],
    },
    {
        "name": "workflow-status",
        "body_filename": "workflow-status.md",
        "version": "1.0.0",
        "description": (
            "Use ONLY when the user explicitly types "
            "`/mahavishnu:workflow-status` or selects this Skill from "
            "the picker to poll the status of a Mahavishnu-launched "
            "durable workflow. Do not auto-trigger. Routes through "
            "`mcp__mahavishnu__mahavishnu_get_workflow_status` and explains the "
            "difference between durable Prefect flows, Agno agent loops, "
            "and LlamaIndex RAG pipelines so the user can pick the right "
            "polling cadence."
        ),
        "tool_refs": ["mcp__mahavishnu__mahavishnu_get_workflow_status"],
        "allowed_tools": [
            "mcp__mahavishnu__mahavishnu_get_workflow_status",
            "mcp__mahavishnu__mahavishnu_list_workflows",
            "mcp__mahavishnu__mahavishnu_trigger_workflow",
            "Read",
            "Bash(echo:*)",
        ],
        "dependencies": [],
    },
    {
        "name": "ecosystem-status",
        "body_filename": "ecosystem-status.md",
        "version": "1.0.0",
        "description": (
            "Use ONLY when the user explicitly types "
            "`/mahavishnu:ecosystem-status` or selects this Skill from "
            "the picker to render a cross-component health snapshot of "
            "the Bodai ecosystem from Mahavishnu's vantage point. Do not "
            "auto-trigger. Routes through `mcp__mahavishnu__mahavishnu_ecosystem_status` "
            "and explains the `sections` parameter plus the degraded-"
            "adapter flag so the user can interpret a partial report "
            "correctly."
        ),
        "tool_refs": ["mcp__mahavishnu__mahavishnu_ecosystem_status"],
        "allowed_tools": [
            "mcp__mahavishnu__mahavishnu_ecosystem_status",
            "mcp__mahavishnu__get_health",
            "mcp__mahavishnu__mahavishnu_list_adapters",
            "Read",
            "Bash(echo:*)",
        ],
        "dependencies": [],
    },
]


_SERVER_KEY = "mahavishnu"


# Name-indexed view of the static catalog — built once at module load
# so the body loader can do O(1) lookups instead of scanning the list.
_STATIC_SKILLS_BY_NAME: dict[str, dict[str, Any]] = {
    entry["name"]: entry for entry in _STATIC_SKILLS
}


# --- Body source (server-specific) ------------------------------------


def _read_body(filename: str) -> str:
    """Load a skill body from the catalog, asserting the file exists."""
    path = _CATALOG_DIR / filename
    if not path.is_file():
        msg = f"Skill body {filename!r} missing from catalog at {path}"
        raise FileNotFoundError(msg)
    return path.read_text(encoding="utf-8")


def _body_loader(name: str) -> str:
    """Factory's body source: read the file from disk.

    The factory's ``_build_unsigned_metadata`` calls this on demand
    for any catalog entry that names a body. The factory strips the
    returned string and computes the B-6 content_hash from the
    stripped bytes.
    """
    return _read_body(_STATIC_SKILLS_BY_NAME[name]["body_filename"])


# --- Signing policy (server-specific) ---------------------------------


def _sign(metadata: SkillCanonicalSchema) -> SkillCanonicalSchema:
    """Apply an ed25519 signature using the lifespan-owned signer.

    The factory hands the unsigned metadata to this callable and
    receives the signed copy. Acquires the signer via
    :func:`mahavishnu.mcp.signer_feed.get_signer_feed_state`
    (lifespan-owned), canonicalizes via mahavishnu's local
    :func:`canonical_payload_for_signing` (which strips the
    ``signature`` + ``server_pubkey_id`` fields before signing so
    the signature doesn't cover itself), and attaches the result.

    Raises if the signer feed state isn't initialized (server
    still starting up, or pre-Phase-1.5 lite mode). The factory
    converts the exception into the standard error envelope.
    """
    from mahavishnu.mcp.signer_feed import get_signer_feed_state
    from mahavishnu.skills_signer import canonical_payload_for_signing

    state = get_signer_feed_state()
    if state is None or state.signer is None:
        msg = "signer not initialized (server may still be starting up)"
        raise RuntimeError(msg)

    canonical = canonical_payload_for_signing(metadata.to_dict())
    signed = state.signer.sign(canonical)
    return metadata.model_copy(
        update={
            "signature": signed.signature_b64,
            "server_pubkey_id": signed.key_id,
        }
    )


# --- B-7 cycle bump (server-specific) ---------------------------------


def _on_call() -> None:
    """B-7: bump ``SignerFeedState.cycles_total`` on every tool call.

    The factory invokes this at the start of every list_skills and
    get_skill call so the four mandatory feed signals stay
    accurate. No-op if the signer feed state isn't initialized
    yet (matches the pre-refactor behavior).
    """
    from mahavishnu.mcp.signer_feed import get_signer_feed_state

    state = get_signer_feed_state()
    if state is not None:
        state.record_cycle()


# --- Tool registration ------------------------------------------------


def register_skill_tools(app: FastMCP) -> None:
    """Register ``mahavishnu_list_skills`` and ``mahavishnu_get_skill`` MCP tools.

    Idempotent at module level (the static catalog is loaded once at
    import). Calling this twice is safe — FastMCP's ``@app.tool``
    decorator is idempotent within a single ``app`` instance.

    Delegates to :func:`mcp_common.skills_tools.build_register_skills_tools`
    with mahavishnu's catalog, body source, signing policy, cycle-bump
    hook, and tool name prefix. The wire shape, allowlist enforcement,
    and envelope contract all live in the factory; mahavishnu only owns
    the data, the signer, and the prefix.

    The tools access the lifespan-owned :class:`SkillsSigner` via
    ``get_signer_feed_state()``; if the server is running without the
    Phase 1.5 wiring (lite mode / pre-startup), both tools return an
    error envelope rather than raising.
    """
    build_register_skills_tools(
        server_key=_SERVER_KEY,
        catalog=_STATIC_SKILLS,
        body_loader=_body_loader,
        sign=_sign,
        on_call=_on_call,
        tool_name_prefix=f"{_SERVER_KEY}_",
        # The hook and any in-flight clients expect the
        # "mahavishnu_" prefix on both tool names.
    )(app)


__all__ = ["register_skill_tools"]
