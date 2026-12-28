---
status: active
role: implementation
kind: plan
date: 2026-12-27
last_reviewed: 2026-12-27
superseded_by:
blocks_on: []
topic: encrypted-sqlite
title: "SQLCipher-backed EncryptedSQLite storage"
related:
  - docs/specs/2026-12-27-sqlcipher-encrypted-sqlite-design.md
review:
  - 2026-12-27: final two-agent review (implementation-readiness + adversarial technical/security) — findings propagated into phases/validation
  - 2026-12-27: second-round multi-agent review (sqlite-specialist, security-auditor, backend-developer, observability-incident-lead, mcp-integration-expert lenses + random data-retention-specialist generalist) — findings reconciled
  - 2026-12-27: independent structure/contract review — findings reconciled
  - 2026-12-27: independent technical/security review — findings reconciled
requirements:
  - id: REQ-SQLCIPHER-001
    title: "EncryptedSQLite keeps the database encrypted on disk while open, including WAL/SHM, with no plaintext database file"
  - id: REQ-SQLCIPHER-002
    title: "Key handling fails closed and supports key rotation without logging secrets"
  - id: REQ-SQLCIPHER-003
    title: "Legacy Fernet .enc files migrate atomically to SQLCipher with a backup and failure rollback"
  - id: REQ-SQLCIPHER-004
    title: "Integrity, backup, restore, pool APIs, and documentation reflect SQLCipher 4 (AES-256-CBC + HMAC-SHA512)"
---

# SQLCipher-backed EncryptedSQLite storage

**Spec:** [`docs/specs/2026-12-27-sqlcipher-encrypted-sqlite-design.md`](../specs/2026-12-27-sqlcipher-encrypted-sqlite-design.md)

## 1. Outcome

`mahavishnu/storage/encrypted_sqlite.py` opens and writes a SQLCipher 4
database directly at the existing `.enc` path. No plaintext `.db` exists
while the connection is open, wrong or missing keys fail closed, existing
Fernet-encrypted files migrate in place with a backup, and the module's
documentation no longer claims AES-256-GCM when it is running a different
cipher.

Success signal: the acceptance tests in the spec pass; `rg -n 'AES-256-GCM' mahavishnu/storage/encrypted_sqlite.py` is empty for the
current path; a real database opened with `EncryptedSQLite` has only the
SQLCipher file on disk (plus encrypted WAL) and opens with the key from
`SQLCIPHER_KEY`.

## 2. Goals

1. Replace the Fernet whole-file wrapper with `sqlcipher3` (SQLCipher 4.x)
   behind the existing `EncryptedSQLite` API.
2. Keep the `.enc` path convention and `SQLCIPHER_KEY` / `encryption_key`
   contracts; add `rotate_key()`.
3. Provide an idempotent, atomic migration for legacy Fernet `.enc` files
   that never leaves plaintext behind.
4. Keep health semantics unchanged; correct stale documentation and add tests proving no plaintext files
   while connected.

## 3. Non-Goals

- No migration of callers in other repos beyond the files named in §6;
  there are currently no production callers at all (only tests and a
  docstring mention; verified by rg on 2026-12-27).
- No change to SQLCipher cipher defaults (no custom cipher/KDF settings
  beyond SQLCipher 4 defaults) and no HSM/keychain integration.
- No cross-process connection pool or distributed locking redesign.
- No support for encrypting arbitrary non-SQLite files.

## 4. Current Findings

- `mahavishnu/storage/encrypted_sqlite.py`: docstring says AES-256-GCM
  (lines 7, 59-60) but uses `cryptography.fernet.Fernet` (AES-128-CBC +
  HMAC-SHA256), PBKDF2-SHA256/100k with a fixed salt (lines 156-162),
  whole-file decrypt to `self.db_path` (lines 184-194), re-encrypt and
  unlink on close (lines 301-320), non-atomic write
  (`open(self.enc_path, "wb")`), and failure to remove plaintext on
  encrypt failure.
- `tests/integration/test_encrypted_sqlite.py:4` already notes SQLCipher's
  `pysqlcipher3` was avoided for Python compatibility; `sqlcipher3==0.7.0`
  now has cp314 wheels for macOS x86_64 and Linux x86_64/aarch64.
- `mahavishnu/core/health_aggregator.py` no longer probes `EncryptedSQLite`:
  `_probe_storage_state()` reads `mahavishnu.core.kv_store`, its docstring
  records that the class "has no production consumer left", and
  `tests/unit/test_health_consistency.py` asserts storage stays healthy
  without `SQLCIPHER_KEY`. Do not change health behavior.
- Current call sites: `EncryptedSQLite`, `.backup(`, `.restore(`, and
  `verify_integrity` have zero callers outside the module (only tests and
  the docstring/architecture doc mention it); this plan treats the class as
  a library surface and leaves orphan-baseline updates to the landing PR.
- API surface to preserve: `connect`, `close`, `execute`, `executemany`,
  `commit`, `rollback`, the `connection` property, async
  `verify_integrity`, `backup`, `restore`, and `EncryptedSQLitePool`
  (`acquire`/`release`/`close_all`).

## 4.5 Requirements

Declared in frontmatter; mirrored here for readers:
`REQ-SQLCIPHER-001` (always-encrypted file model), `REQ-SQLCIPHER-002`
(key fail-closed + rotation), `REQ-SQLCIPHER-003` (legacy migration),
`REQ-SQLCIPHER-004` (integrity/backup/pool/health/docs).

## 4.6 Second-round review corrections (binding)

- Implement every binding rule in the spec's §3.11: zero/truncated `.enc` fail-closed; leftover plaintext `db_path` detection/migration/delete-after-verify (quarantine only on failure); shared `LOCK_SH` on every `connect()` and `LOCK_EX` for rotate/restore/migrate; link/copy `.fernet.bak` before `os.replace`; checkpoint/close before stale `-wal`/`-shm` cleanup; `sqlcipher3.Row` and exception translation; async `verify_integrity`; destination-key-before-backup and verify-before-restore; 0600/0700 modes; deterministic O_EXCL temp plaintext; delete `.fernet.bak` after successful post-rename verification.
- Add explicit Phase 1/2 coverage for `migrate_plaintext_to_encrypted` (`encrypted_sqlite.py`) — retire or rewrite it through the SQLCipher path, include it in Required Code Changes and tests (no `iterdump()` path).
- Add named tests assigned per phase — Phase 1: `test_zero_byte_enc_fails_closed`, `test_named_row_access`, `test_key_never_in_logs_or_exceptions`, `test_no_plaintext_while_open`; Phase 2: `test_rotate_key_refuses_open_connection`, `test_rotate_key_closes_reopens`, `test_backup_restore_verify_and_bak`, `test_concurrent_connect_and_migration_lock`; Phase 3: `test_leftover_plaintext_migrated_and_deleted`, `test_stale_wal_shm_removed_after_close`, `test_concurrent_connect_migrates_once`, `test_fernet_bak_removed_after_migration`, `test_plaintext_temp_residue_cleaned_on_open`.
- Remove the Phase 1 rollback claim that the health feed reports storage degraded: the health probe reads `kv_store` only and this plan makes no `/health` change. Rollback signal is the `encrypted-sqlite.open-failed`/`.key-rejected` log event plus caller exception (no health feed exists for this class).
- Pin validation evidence to SQLCipher 4.22.0, sqlcipher3 0.7.0: `cipher_integrity_check` empty rowset = success, non-empty = corrupt; `Connection.backup` requires destination key first; verify `sqlcipher3.Row` named access.
- Before landing, regenerate `docs/plans/PLAN_INDEX.md` and `docs/plans/EXECUTION_INDEX.md`.

## 5. Implementation Phases

### Phase 1: SQLCipher connection and file model

**Goal:** `EncryptedSQLite` uses `sqlcipher3` for direct encrypted-file I/O
and never creates a plaintext DB.

**Tasks:**

- Final-review propagation: implement shared `LOCK_SH` lifetime, zero-byte fail-closed, `sqlcipher3.Row`, exception translation, 0600/0700 modes, deterministic O_EXCL temp cleanup, and bind keys via `KEY ?`.
- Add a `sqlcipher` optional PEP 735 dependency group
  (`sqlcipher3>=0.7,<0.8`) to `pyproject.toml` and include it in `dev`;
  lazy-import `sqlcipher3` in the module with a clear RuntimeError if
  missing (matches the repo's optional-group pattern, since the class has
  no production consumer); regenerate `uv.lock`.
- In `mahavishnu/storage/encrypted_sqlite.py`, replace Fernet encrypt/
  decrypt/open/close with the SQLCipher connection sequence in spec §3.1:
  open `enc_path`, apply `PRAGMA key` with safe escaping, key-check read,
  `foreign_keys`, `WAL`, `temp_store=MEMORY`.
- Rewrite `execute`/`executemany`/`connection` to use the SQLCipher
  connection (same DB-API shape); keep `EncryptedSQLitePool`.
- Remove plaintext file creation and the encrypt-on-close step; update
  docstrings to SQLCipher 4 (AES-256-CBC + HMAC-SHA512) and mark the
  legacy path as migration-only.
- Keep `key_env_var="SQLCIPHER_KEY"`, `require_encryption`, and
  `EncryptionKeyError` behavior; reject NUL/control characters and
  single-quote-escape the passphrase.

**Exit criteria:** new unit/integration tests show a SQLCipher file at
`.enc`, no `.db`/`-wal`/`-shm` plaintext file while connected, wrong key
raises `EncryptionKeyError`, and existing test fixtures that expect the
old `.db`/`.enc` pair are updated or replaced.

#### Integration Contract

- **Triggered from:** `EncryptedSQLite.connect()` in
  `mahavishnu/storage/encrypted_sqlite.py` (and `EncryptedSQLitePool.acquire()`).
- **Returns to / updates:** the SQLCipher database file at
  `EncryptedSQLite.enc_path` (`<db_path>.enc`) in the SQLCipher 4 format;
  the logical `db_path` is never written.
- **Demonstrable by:** `pytest tests/unit/test_storage_encrypted_sqlite.py tests/integration/test_encrypted_sqlite.py -q`
  with the new assertions (`test_sqlcipher_no_plaintext_while_open`).
- **Rollback signal:** `EncryptionKeyError` or
  `sqlcipher3.DatabaseError` logged as
  `encrypted-sqlite.open-failed` with no plaintext fallback; rollback signal is the `encrypted-sqlite.open-failed`/`.key-rejected` log event plus caller exception; there is no `/health` change.
- **Observability added:** structured log lines
  `encrypted-sqlite.opened` / `.closed` / `.key-rejected` carrying path
  only (never key); no secret-bearing fields.
- **Fulfils:** `REQ-SQLCIPHER-001`
- **Code markers:** `# req: REQ-SQLCIPHER-001` on the connection setup and
  the no-plaintext test names.

### Phase 2: Key rotation, integrity, backup, restore

**Goal:** key lifecycle and maintenance APIs are safe under SQLCipher.

**Tasks:**

- Final-review propagation: `rotate_key`/`restore` checkpoint and close (release own `LOCK_SH`), take `LOCK_EX` non-blocking, re-verify no other holder, replace, reopen under `LOCK_SH`; destination key before `src.backup(dest)`, verify backup before replacing; add Phase 2 tests.
- Implement `async rotate_key(new_key)` as spec §3.3: under `.lock` flock,
  checkpoint WAL, export to a temp SQLCipher DB with the new key via
  `sqlcipher_export`, verify, close, atomic rename, clear stale
  `-wal`/`-shm`, update in-memory key, never log secret; refuse while
  another connection holds the lock/database.
- Reimplement `async verify_integrity()` with `PRAGMA cipher_integrity_check`
  and `PRAGMA integrity_check`, catching `sqlcipher3.DatabaseError`.
- Reimplement `backup()` / `restore()` with the SQLCipher backup API (or
  `sqlcipher_export` — verify API on 0.7.0), never `shutil.copy2`; restore
  under `.lock` flock with checkpoint, stale sidecar cleanup, atomic rename.
- Ensure `close()` is idempotent and never leaves temp files.

**Exit criteria:** rotation test passes (new key opens, old key rejected);
backup/restore round-trip test passes; `verify_integrity()` returns False
for tampered/truncated files; no temp plaintext files remain after
failure paths.

#### Integration Contract

- **Triggered from:** `EncryptedSQLite.rotate_key()`,
  `verify_integrity()`, `backup()`, `restore()` in
  `mahavishnu/storage/encrypted_sqlite.py`.
- **Returns to / updates:** the existing `.enc` SQLCipher file (atomic
  replacement on rotation/restore) and, for `backup()`, the caller-supplied
  backup path.
- **Demonstrable by:** `pytest tests/unit/test_storage_encrypted_sqlite.py -q -k "rotate or integrity or backup or restore"`.
- **Rollback signal:** `encrypted-sqlite.rekey-failed` /
  `.integrity-failed` log event plus the caller's retained old-key copy
  (operator rollback is restoring the previous backup).
- **Observability added:** log events `.rekeyed` (timestamp, path),
  `.integrity-check` (boolean), `.backup` (path only).
- **Fulfils:** `REQ-SQLCIPHER-002`, `REQ-SQLCIPHER-004`
- **Code markers:** `# req: REQ-SQLCIPHER-002` on `rotate_key`,
  `# req: REQ-SQLCIPHER-004` on integrity/backup helpers.

### Phase 3: Legacy Fernet migration and fail-closed behavior

**Goal:** an existing `.enc` from the old wrapper is converted without
data loss or plaintext leakage; failures leave the original intact.

**Tasks:**

- Final-review propagation: after verified SQLCipher migration delete `db_path`/`-wal`/`-shm` and `.fernet.bak` (log `encrypted-sqlite.legacy-backup-removed`); never initialize over a zero/truncated `.enc`; bind `ATTACH ... KEY ?`; add the Phase 3 tests including stale `-wal`/`-shm` and concurrent-connect.
- Add a private legacy Fernet decrypt helper using PBKDF2-HMAC-SHA256
  100k with the fixed old salt, confined to `_migrate_legacy()`; detect
  legacy by Fernet prefix (`gAAAAA`) / SQLCipher key-check as in spec §3.4.
- Take an exclusive `<enc_path>.lock` flock around detect→migrate→rename so
  concurrent connects migrate once; write the temp plaintext with mode
  0600, run the plaintext→encrypted SQLCipher conversion
  (`ATTACH ... AS encrypted KEY ?` (bound parameter); `SELECT sqlcipher_export('encrypted'); DETACH`), checkpoint/close, delete stale `-wal`/`-shm`, atomic rename to `enc_path`, keep legacy ciphertext transiently as `enc_path + ".fernet.bak"` (0600), then after verified key-check read delete `db_path`/`-wal`/`-shm` and `.fernet.bak` (log event). On any failure restore/keep original and raise
  `EncryptionKeyError`; remove temp files in `finally`.
- Fix docstrings/comments claiming AES-256-GCM including
  `docs/architecture/MEMORY_ARCHITECTURE.md:1332`; leave
  `mahavishnu/core/health_aggregator.py` and its tests unchanged (the
  probe reads `kv_store` and must stay healthy without `SQLCIPHER_KEY`).

**Exit criteria:** legacy fixture migrates; a corrupt legacy file leaves
the original untouched and raises; `.fernet.bak` is removed after verified migration (unless explicit opt-out);
no temp plaintext remains; `tests/unit/test_health_consistency.py` passes
unchanged in intent.

#### Integration Contract

- **Triggered from:** `EncryptedSQLite.connect()` when
  `enc_path.exists()` (legacy detection/migration runs inside that call).
- **Returns to / updates:** replaces `enc_path` with a SQLCipher DB
  (atomic rename) and writes `enc_path + ".fernet.bak"`; no health feed
  changes.
- **Demonstrable by:** `uv run pytest tests/integration/test_encrypted_sqlite.py -q -k "legacy_migration or stale_wal or concurrent_connect"`
  and the existing health tests (`uv run pytest tests/unit/test_health_consistency.py -q`)
  passing unchanged.
- **Rollback signal:** `encrypted-sqlite.legacy-migration-failed` log
  event; original ciphertext remains at `enc_path` (restore from
  `.fernet.bak` if needed).
- **Observability added:** migration log event with row/byte counts (no
  contents, no key).
- **Fulfils:** `REQ-SQLCIPHER-003`, `REQ-SQLCIPHER-004`
- **Code markers:** `# req: REQ-SQLCIPHER-003` on `_migrate_legacy` and
  the migration test.

### Phase 4: Tests, documentation, and clean-up

**Goal:** the new contract is pinned and stale claims are gone.

**Tasks:**

- Final-review propagation: keep validation/Required Code Changes canonical across spec §3.11 and plan; update plan/execution indexes before landing.
- Replace/update tests in `tests/unit/test_storage_encrypted_sqlite.py`
  and `tests/integration/test_encrypted_sqlite.py`; add explicit
  no-plaintext, wrong-key, rotation, migration, backup/restore, and
  concurrent-read assertions.
- Update `mahavishnu/storage/encrypted_sqlite.py` docstrings and
  `docs/architecture/MEMORY_ARCHITECTURE.md:1332` (and any other docs)
  claiming AES-256-GCM or Fernet as the current path.
- Update `tests/unit/test_sql_injection_audit.py` if the rewritten SQL
  surface needs new audit assertions (no interpolated identifiers).

**Exit criteria:** the full spec acceptance checks pass; no current-path
docstring says GCM/Fernet; test names carry requirement markers.

#### Integration Contract

- **Triggered from:** the pytest suite and `rg` documentation checks in
  spec §5; merge gate `crackerjack run -v -f`.
- **Returns to / updates:** test files and docstrings in the two modules.
- **Demonstrable by:** `uv run pytest tests/unit/test_storage_encrypted_sqlite.py tests/integration/test_encrypted_sqlite.py tests/unit/test_health_consistency.py -q`.
- **Rollback signal:** failing storage/health tests in the merge gate.
- **Observability added:** none beyond the log events above (test-only
  phase).
- **Fulfils:** `REQ-SQLCIPHER-004`
- **Code markers:** `# req: REQ-SQLCIPHER-004` on the doc/health-fix
  lines.

## 6. Required Code Changes

- [ ] `pyproject.toml`, `uv.lock` — add the optional `sqlcipher` group
  (`sqlcipher3>=0.7,<0.8`) and include it in `dev`; lock.
- [ ] `mahavishnu/storage/encrypted_sqlite.py` — rewrite codec/connection,
  key handling, rotation, legacy migration, integrity/backup/restore,
  docstrings.
- [ ] `docs/architecture/MEMORY_ARCHITECTURE.md` — correct the
  `EncryptedSqlite` AES-256-GCM row.
- [ ] `tests/unit/test_storage_encrypted_sqlite.py`,
  `tests/integration/test_encrypted_sqlite.py` — new assertions and
  migration fixture; update SQL-injection audit expectations if needed;
  update orphan baseline if landing exposes new orphaned symbols.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `uv run pytest tests/unit/test_storage_encrypted_sqlite.py tests/integration/test_encrypted_sqlite.py -q` | all pass; no plaintext file assertions | test output |
| `uv run pytest tests/unit/test_health_consistency.py tests/integration/mcp/test_health_aggregator.py -q` | pass unchanged (no health edits) | test output |
| `rg -n 'AES-256-GCM' mahavishnu/storage/encrypted_sqlite.py` | no current-path claim (only legacy helper/doc notes if any) | rg output |
| `rg -n 'fernet' mahavishnu/storage/encrypted_sqlite.py` | only legacy migration helper mentions | rg output |
| `uv run python -c "import sqlcipher3; print(sqlcipher3.__file__)"` on cp314 macOS x86_64 | imports from installed wheel | command output |
| `crackerjack run -v -f` (operator gate) | clean | gate output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| `sqlcipher3` wheel unavailable for a deployment platform/Python | Medium | Plan records the verified wheel matrix; fail with a clear install message; fallback is building the wheel from source with `SQLCipher` headers, documented as an operator step. |
| Wrong SQLCipher `PRAGMA key` quoting or injection | Low | Escape single quotes, reject NUL/control chars, never interpolate identifiers; tests with quote/NUL keys. |
| Legacy migration loses data | Low | Atomic temp+rename, keep `.fernet.bak`, test failure/rollback paths. |
| Existing callers relied on plaintext `db_path` existing while open | Medium | rg shows no production importers; tests are updated; document that `db_path` is logical only. |
| Key rotation mid-write corrupts DB | Low | Require no active writer/transaction; test refusal path. |

## 9. Decision Rule

Done enough when the documented API stays compatible, the spec's
acceptance checks pass, and no code path can write a plaintext database
file; if scope must be cut, cut phases 4's extra audit coverage first,
never the no-plaintext guarantee or migration rollback.
