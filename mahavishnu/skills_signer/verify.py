"""Signature verification for Phase 2/6 installers.

Thin re-export shim. The canonical implementation lives in
:mod:`mcp_common.skills_signer.verify`.

This module is the trust boundary. Every Bodai client that materializes
a Skill or Agent from a server-supplied body MUST call
:func:`verify_signature` BEFORE writing to ``~/.claude/skills/`` or
``~/.claude/agents/``. A failed verification means:

- The server's pubkey manifest does not include the claimed ``key_id``
  (the server rotated its key without telling you, or you have a stale
  manifest), OR
- The signature was computed over different bytes (MITM, corruption,
  or a malicious server substituting a tampered body).

In either case, the caller MUST abort the install and surface a clear
error. The installer must NEVER silently fall back to "unsigned but
trust me" — Phase 1.5's whole purpose is to make signing mandatory.
"""

from __future__ import annotations

from mcp_common.skills_signer.verify import verify_signature

__all__ = ["verify_signature"]
