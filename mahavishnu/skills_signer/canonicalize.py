"""Deterministic JSON canonicalization for signature payloads.

Thin re-export shim. The canonical implementation lives in
:mod:`mcp_common.skills_signer.canonicalize`.

All Bodai servers and clients MUST canonicalize SkillMetadata /
AgentMetadata instances using :func:`canonicalize_payload` before
signing or verifying. The wire format is canonicalized UTF-8 JSON
bytes — signatures are computed over those bytes only.

Canonicalization rules (intentionally simple):

- UTF-8 encoded
- ``json.dumps(obj, sort_keys=True, separators=(",", ":"))``
- No whitespace, sorted keys, no trailing newline
- ``ensure_ascii=False`` so non-ASCII strings round-trip cleanly

For SkillMetadata / AgentMetadata that include their own ``signature``
and ``server_pubkey_id`` fields, use
:func:`canonical_payload_for_signing` instead — it strips the
post-signing annotation fields before canonicalization so the
signature is not computed over itself.
"""

from __future__ import annotations

from mcp_common.skills_signer.canonicalize import (
    SIGNATURE_FIELDS_TO_STRIP,
    canonical_payload_for_signing,
    canonicalize_payload,
)

__all__ = [
    "SIGNATURE_FIELDS_TO_STRIP",
    "canonical_payload_for_signing",
    "canonicalize_payload",
]
