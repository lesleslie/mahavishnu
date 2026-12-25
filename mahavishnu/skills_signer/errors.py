"""Exception hierarchy for the skills_signer package.

Thin re-export shim. The canonical exception classes live in
:mod:`mcp_common.skills_signer.errors`.

The verify boundary is the trust anchor for Phase 2/6 installers — when
verification fails, the caller must distinguish why so it can take the
right action. The hierarchy mirrors the failure modes:

- :class:`UnknownKeyIdError` — the key_id is not in the manifest. Likely
  cause: the server rotated its key without telling you. Action:
  re-fetch ``/health`` and retry; if still missing, fail-closed.

- :class:`MalformedManifestError` — the manifest data itself is wrong
  (missing fields, bad base64, unsupported algorithm). Action:
  fail-closed; do not retry.

- :class:`SkillsSignerError` — base class. Catching this catches every
  signer failure, which is useful at the install boundary but loses
  the ability to dispatch by failure mode.
"""

from __future__ import annotations

from mcp_common.skills_signer.errors import (
    InvalidManifestAlgorithmError,
    MalformedManifestError,
    SkillsSignerError,
    UnknownKeyIdError,
)

__all__ = [
    "InvalidManifestAlgorithmError",
    "MalformedManifestError",
    "SkillsSignerError",
    "UnknownKeyIdError",
]
