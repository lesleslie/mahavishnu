"""Public-key manifest pinned in each Bodai server's ``/health``.

Thin re-export shim. The canonical implementation lives in
:mod:`mcp_common.skills_signer.manifest`.

A :class:`PubkeyManifest` maps ``key_id`` -> :class:`PubkeyManifestEntry`.
Servers publish the manifest under
``/health`` -> ``checks.skills_signer.pubkeys`` so clients can verify
signatures without an out-of-band key-exchange step.

Lifecycle state (counters, timestamps, generation tokens) lives in
``mahavishnu.mcp.signer_feed.SignerFeedState``, NOT here. This keeps the
manifest a pure data structure that replicates identically across
the 5 Bodai servers.
"""

from __future__ import annotations

from mcp_common.skills_signer.manifest import (
    SUPPORTED_ALGORITHM,
    PubkeyManifest,
    PubkeyManifestEntry,
    _public_key_to_b64,  # noqa: F401  # private helper preserved for existing callers
    build_pubkey_manifest,
    manifest_entry_from_dict,
    manifest_from_dict,
    merge_manifests,
)

__all__ = [
    "SUPPORTED_ALGORITHM",
    "PubkeyManifest",
    "PubkeyManifestEntry",
    "build_pubkey_manifest",
    "manifest_entry_from_dict",
    "manifest_from_dict",
    "merge_manifests",
]
