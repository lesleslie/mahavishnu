"""Signing API for Bodai skill/agent metadata.

Thin re-export shim. The canonical implementation lives in
:mod:`mcp_common.skills_signer.sign`.

A :class:`SkillsSigner` wraps a single :class:`Keypair` and provides
:meth:`sign` for callers (Phase 1 ``get_skill`` / ``get_agent`` MCP
tool handlers). The signer also exposes :meth:`pubkey_manifest`
for publication in ``/health``.

Signatures are over canonicalized UTF-8 JSON bytes (see
:mod:`skills_signer.canonicalize`). The caller is responsible for
canonicalization; this module does NOT canonicalize internally so
that callers can sign pre-canonicalized payloads efficiently (e.g.
when the canonical bytes are already cached).
"""

from __future__ import annotations

from mcp_common.skills_signer.sign import SignedPayload, SkillsSigner

__all__ = ["SignedPayload", "SkillsSigner"]
