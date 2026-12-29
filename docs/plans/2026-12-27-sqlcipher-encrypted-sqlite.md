---
status: complete
role: implementation
kind: plan
date: 2026-12-27
last_reviewed: 2026-12-29
superseded_by:
blocks_on: []
authorization: authorized
topic: encrypted-sqlite
title: "EncryptedSQLite docstring truth-fix — SQLCipher build-out deferred"
related:
  - docs/specs/2026-12-27-sqlcipher-encrypted-sqlite-design.md
review:
  - 2026-12-27: final two-agent review (implementation-readiness + adversarial technical/security) — findings propagated into phases/validation
  - 2026-12-27: second-round multi-agent review (sqlite-specialist, security-auditor, backend-developer, observability-incident-lead, mcp-integration-expert lenses + random data-retention-specialist generalist) — findings reconciled
  - 2026-12-27: independent structure/contract review — findings reconciled
  - 2026-12-27: independent technical/security review — findings reconciled
  - 2026-12-28: narrowed to the documentation truth-fix after the plan-corpus audit; SQLCipher build-out deferred
requirements:
  - id: REQ-SQLCIPHER-004
    title: "EncryptedSQLite documentation states the cipher it actually uses (Fernet/AES-128-CBC), not AES-256-GCM"
---

# EncryptedSQLite docstring truth-fix — SQLCipher build-out deferred

**Narrowed 2026-12-28.** The original four-phase SQLCipher plan was deferred
in favour of this documentation fix; its design record is
[`docs/specs/2026-12-27-sqlcipher-encrypted-sqlite-design.md`](../specs/2026-12-27-sqlcipher-encrypted-sqlite-design.md)
(now `superseded`). The full 2026-12-27 plan revision remains in git history.

## 1. Outcome

`mahavishnu/storage/encrypted_sqlite.py` tells the truth about the cipher it
uses. The docstring claims **AES-256-GCM** (lines 7, 59–60) while the code uses
`cryptography.fernet.Fernet` (AES-128-CBC + HMAC-SHA256) with PBKDF2-SHA256 and
a fixed salt; `docs/architecture/MEMORY_ARCHITECTURE.md` repeats the AES-256-GCM
claim. Correct both. No runtime behaviour changes.

## 2. Why narrowed

`EncryptedSQLite` has **zero production callers**; `mahavishnu/core/health_aggregator.py`
records it as decommissioned and its health test asserts storage stays healthy
without `SQLCIPHER_KEY`. The rotation/migration/backup build-out was library
engineering for unused code. Revisit only if a consumer is planned; the
deferred plan targeted Python 3.14 and verified `sqlcipher3` cp314 wheels only,
so re-check wheel availability against the fleet's Python 3.15 target.

## 3. Required change

- [x] `mahavishnu/storage/encrypted_sqlite.py` (lines 7, 59–60): replace the
  AES-256-GCM claim with the cipher actually used (Fernet — AES-128-CBC +
  HMAC-SHA256 — with PBKDF2-SHA256), and point at the superseded SQLCipher
  design as the deferred option.
- [x] `docs/architecture/MEMORY_ARCHITECTURE.md`: correct the `EncryptedSqlite`
  row that claims AES-256-GCM.
- [x] No dependency added, no `uv.lock` change, no code-behaviour change.

## 4. Integration Contract

- **Triggered from:** developer/operator reading `EncryptedSQLite` or the memory
  architecture document (no runtime entry point).
- **Returns to / updates:** the module docstring and the architecture document.
- **Demonstrable by:** `rg -n 'AES-256-GCM' mahavishnu/storage/encrypted_sqlite.py docs/architecture/MEMORY_ARCHITECTURE.md`
  returns no claim that `EncryptedSQLite` uses AES-256-GCM, and
  `uv run pytest tests/unit/test_storage_encrypted_sqlite.py tests/integration/test_encrypted_sqlite.py -q` passes unchanged.
- **Rollback signal:** n/a — documentation-only change; a wrong claim is
  visible to review.
- **Observability added:** n/a — documentation-only change.
- **Fulfils:** `REQ-SQLCIPHER-004`

## 5. Decision Rule

Done when both documents name the cipher actually used. Anything beyond that
belongs to the deferred SQLCipher design and requires explicit operator
authorization to reopen.
