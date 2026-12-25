"""ed25519 keypair generation and serialization.

Thin re-export shim. The canonical implementation lives in
:mod:`mcp_common.skills_signer.keys`.

A Bodai server ships ONE ed25519 signing keypair per installation.
The public key half is published in the server's ``/health`` response
under ``feed.skills_signer.pubkey`` so that any client can verify a
signature without out-of-band key exchange.
"""

from __future__ import annotations

from mcp_common.skills_signer.keys import (
    KEY_ID_BYTES,
    Keypair,
    _derive_key_id,  # noqa: F401  # private helper preserved for existing callers
    generate_keypair,
    load_or_create_keypair,
    public_key_from_bytes,
)

__all__ = [
    "KEY_ID_BYTES",
    "Keypair",
    "generate_keypair",
    "load_or_create_keypair",
    "public_key_from_bytes",
]
