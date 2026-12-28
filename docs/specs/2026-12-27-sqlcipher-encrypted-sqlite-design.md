---
status: complete
role: superseded
kind: spec
date: 2026-12-27
last_reviewed: 2026-12-28
superseded_by: docs/plans/2026-12-27-sqlcipher-encrypted-sqlite.md
blocks_on: []
topic: encrypted-sqlite
title: "Encrypted SQLite storage on SQLCipher — design"
related:
  - docs/plans/2026-12-27-sqlcipher-encrypted-sqlite.md
review:
  - 2026-12-27: final two-agent review (implementation-readiness + adversarial technical/security) — findings propagated into phases/validation
  - 2026-12-27: second-round multi-agent review (sqlite-specialist, security-auditor, backend-developer, observability-incident-lead, mcp-integration-expert lenses + random data-retention-specialist generalist) — findings reconciled
  - 2026-12-27: independent structure/contract review — findings reconciled
  - 2026-12-27: independent technical/security review — findings reconciled
---

# Encrypted SQLite storage on SQLCipher — design

> **Superseded 2026-12-28 — build-out deferred.** The SQLCipher build-out
> described here is deferred: `EncryptedSQLite` has no production caller and
> the health probe treats it as decommissioned. The live plan was narrowed to
> the documentation truth-fix (`docs/plans/2026-12-27-sqlcipher-encrypted-sqlite.md`).
> This file is kept as the design record for a future SQLCipher investment.

## 1. Why

Mahavishnu's `mahavishnu/storage/encrypted_sqlite.py` exists to keep
sensitive local SQLite databases (code graphs, session state) encrypted at
rest. It does not do that correctly today:

- It claims "AES-256-GCM" (lines 7 and 59-60) but uses
  `cryptography.fernet.Fernet`, which is **AES-128-CBC + HMAC-SHA256**.
- It derives the key with PBKDF2-HMAC-SHA256 at 100k iterations and a
  **fixed salt** (`b"mahavishnu_sql_encryption"`), so the same passphrase
  produces the same key for every database and there is no per-database
  salt.
- `connect()` decrypts the whole `.db.enc` file into a plaintext `.db`
  next to it; `close()` re-encrypts and unlinks it. Crash or a failed
  encrypt leaves full plaintext on disk, WAL/SHM side files are not
  handled by the encrypt step, and the re-encrypt write is non-atomic.
- It is O(database size) to open and close, cannot be shared by concurrent
  processes safely, and fails open if encryption on close fails.

The observable outcome wanted: a SQLite database that stays encrypted on
disk for its whole lifetime — while open, during writes, and after a
crash — using a maintained library with a documented cipher suite, key
derivation, and key rotation. The encrypted file path must remain the
existing `EncryptedSQLite.db_path` + `.enc` convention so callers (and the
health/tests that name `SQLCIPHER_KEY`) keep working.

## 2. Fresh-reader acceptance bar

A reader with none of the author's context can build from this spec because:

- The only binding to evaluate is `sqlcipher3>=0.7,<0.8` (verified 0.7.0
  on PyPI 2026-12-27; import `sqlcipher3`/`sqlcipher3.dbapi2`; DB-API
  2.0; prebuilt wheels exist for `cp314` on `macosx_10_15_x86_64`,
  `manylinux_2_28_x86_64`, and aarch64). It replaces the Fernet file
  wrapper; no C toolchain is needed on the supported platforms because
  wheels are published. Add it as an optional `sqlcipher` dependency group
  with a lazy import and clear error, since the class currently has no
  production consumer.
- Every behavior below names the file and method it changes.
- Acceptance checks are commands or named tests, not prose.

## 3. Design

### 3.1 File model

`EncryptedSQLite(db_path)` keeps the public shape:

- `self.db_path` — the logical path (never created or written by the
  encrypted store).
- `self.enc_path = db_path.with_suffix(db_path.suffix + ".enc")` — the
  **SQLCipher database file itself** (not a Fernet blob). SQLCipher reads
  and writes this path directly; no plaintext `.db` file is ever created.

Opening the encrypted file:

1. Open `sqlcipher3.connect(self.enc_path)`.
2. Apply the key: `PRAGMA key = '<single-quote-escaped passphrase>'`
   (`'` doubled; reject NUL and control characters). Keys are never logged.
3. Verify the key with a real read (`SELECT count(*) FROM sqlite_master`).
   A wrong key or a non-SQLCipher file raises `sqlcipher3.DatabaseError`;
   translate to `EncryptionKeyError` (existing class) and fail closed.
4. Set `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`, and
   `PRAGMA temp_store = MEMORY` (SQLCipher encrypts the main DB and its
   WAL/journal; keeping temp tables in memory avoids plaintext temp files
   from large sorts).
5. Rely on SQLCipher 4 defaults: AES-256-CBC with per-page HMAC-SHA512,
   PBKDF2-HMAC-SHA512 (256,000 iterations), random per-database salt in
   the header.

`close()` only closes the SQLCipher connection. It must not decrypt,
copy, or unlink anything.

### 3.2 Library choice

| Option | Why not chosen |
|---|---|
| `sqlcipher3>=0.7,<0.8` (0.7.0 verified; coleifer) | Chosen: DB-API 2.0 for SQLCipher 4.x, active, cp314 wheels for macOS x86_64 + Linux x86_64/aarch64. |
| `sqlcipher3-binary==0.6.0` | SQLCipher 3.x and GitHub-reported wheels are Linux-only; no macOS wheel. |
| `pysqlcipher3==1.2.0` | Unmaintained sdist only; earlier repo note (`tests/integration/test_encrypted_sqlite.py:4`) already cited Python-version breakage. |
| Keep Fernet / app-level AES-GCM | Whole-file decrypt still leaves plaintext while open and cannot support concurrency; unless the connection is kept entirely in memory (not compatible with a file-backed DB API). |

### 3.3 Key handling and rotation

- `EncryptedSQLite.__init__` keeps `encryption_key`, `key_env_var`
  (`SQLCIPHER_KEY`), `require_encryption`. A missing key with
  `require_encryption=True` raises `EncryptionKeyError` before opening
  the file (fail closed); `require_encryption=False` opens only when the
  file is absent (new unencrypted DB is a migration path only when
  explicitly requested; the default remains encryption-required).
- `async def rotate_key(self, new_key: str) -> None` exports the
  database to a temporary SQLCipher file with the new key
  (`ATTACH DATABASE '<tmp_new>' AS encrypted KEY ?;` (bind key as a parameter)
  SELECT sqlcipher_export('encrypted'); DETACH DATABASE encrypted;`) under an exclusive `\<enc_path>.lock`flock after`PRAGMA wal_checkpoint(TRUNCATE)`; it verifies a read, closes the old connection, atomically renames the new file over `enc_path`, clears stale `-wal`/`-shm`sidecars, and updates`self.encryption_key`in memory.`PRAGMA rekey\` is not run inside a transaction (SQLCipher
  rejects/unsafely handles it in WAL mode or with concurrent connections).
  A second open connection/lock holder causes a refusal before any rename.
- The key is never written to logs, error messages, or health payloads.
  `encryption_key` is excluded from `repr`/diagnostics.

### 3.4 Legacy Fernet migration

Existing `.enc` files from the old wrapper are whole-file Fernet
ciphertext with PBKDF2-HMAC-SHA256 (100k, fixed salt
`b"mahavishnu_sql_encryption"`). On `connect()`, when the file exists:

1. Detect legacy first: a Fernet token begins with ASCII `gAAAAA` (or is
   tried with `_legacy_decrypt` only after the SQLCipher key-check
   fails). Otherwise try opening as SQLCipher and run the key-check read
   (`SELECT count(*) FROM sqlite_master`); success ⇒ already SQLCipher.
2. On legacy detection, decrypt with the old KDF (private
   `_legacy_decrypt` helper; fixed salt kept only here).
3. Write the decrypted legacy bytes to a **0600 temporary** plaintext
   file, then run the standard SQLCipher conversion from that plaintext
   database: `ATTACH DATABASE '<enc.new>' AS encrypted KEY ?;` (bind key as a parameter)` `SELECT sqlcipher_export('encrypted');` `DETACH DATABASE encrypted;`then`PRAGMA wal_checkpoint(TRUNCATE)`and close both connections. Remove the temp plaintext and any temp`-wal`/`-shm`in`finally\`.
4. Before replacing `enc_path`, remove stale `enc_path + "-wal"` and
   `enc_path + "-shm"` (old wrapper residue and leftover SQLCipher
   sidecars); atomically rename `.enc.new` over `enc_path`; keep the
   original ciphertext as `enc_path + ".fernet.bak"` with mode 0600
   (retention: delete after verification; documented policy).
5. Log counts (never contents). If any step fails, restore the original
   and raise `EncryptionKeyError`; never leave the plaintext temp behind.
   A `SIGKILL` during temp creation can leave the 0600 temp file until
   cleanup; document this residual risk and clean stale temp files on the
   next locked open.

The migration runs only when a legacy file is detected and is idempotent.

### 3.5 Integrity, backup, restore, pool

- `async def verify_integrity()` (current signature is async) checks
  `PRAGMA cipher_integrity_check` and `PRAGMA integrity_check` on the open
  SQLCipher connection; catches `sqlcipher3`'s `DatabaseError` and returns
  `False` rather than revealing the key on error.
- `backup(backup_path)` opens a second SQLCipher connection at
  `backup_path`, sets the same key, and uses SQLite/SQLCipher's backup API
  (or `sqlcipher_export` when the backup API is unavailable — verify on
  sqlcipher3 0.7.0 and pin in a test), never `shutil.copy2` of a live
  WAL-mode file. `restore` runs under the same `.lock` flock, checkpoints
  and removes stale `-wal`/`-shm`, and atomically renames a temp restore
  into `enc_path`. Both copy ciphertext only (no plaintext intermediate).
- `EncryptedSQLitePool` still returns/leaves `EncryptedSQLite` instances
  (the class is `EncryptedSQLitePool`, not `EncryptedConnectionPool`).
  SQLCipher connections are per-process and can be used with existing
  locking. `async connect()/close()`, `execute`, `executemany`, `commit`,
  `rollback`, and the `connection` property keep their current
  signatures; `require_encryption=False` keeps the legacy plaintext
  `db_path` behavior via stdlib `sqlite3` with a warning (compat only).

### 3.6 Health and documentation

- Correct the module docstring and docs claiming "AES-256-GCM" — including
  `docs/architecture/MEMORY_ARCHITECTURE.md:1332` — to state the actual
  suite: AES-256-CBC + HMAC-SHA512 (SQLCipher 4).
- Do **not** change `mahavishnu/core/health_aggregator.py`:
  `_probe_storage_state()` was already rewired off the decommissioned
  `EncryptedSQLite` onto `mahavishnu.core.kv_store`, and
  `tests/unit/test_health_consistency.py` asserts storage is healthy
  without `SQLCIPHER_KEY`. This class currently has no production
  consumer; health/aggregator changes are out of scope.

### 3.7 Threat model and limits

Protects: a lost/stolen disk or backup copy, an at-rest copy read while
another process has the DB open, and crash-time plaintext leakage. Does
not protect: process memory, an attacker who can read the environment
variable or the live process, or OS-level access while the database is
open under a valid key. `SQLCIPHER_KEY` remains the deployment secret.

## 3.11 Second-round review corrections (binding)

These corrections supersede conflicting text above and add required behaviour:

- **Fail closed on zero/truncated `.enc`:** if `enc_path.exists()` and its size is `< 16` bytes (SQLCipher salt) or the file is empty/truncated, raise `EncryptionKeyError`/corruption error; never initialize a fresh DB over an existing file. Add `test_zero_byte_enc_fails_closed`.
- **Leftover legacy plaintext `db_path` (+ `db_path-wal`/`-shm`):** on first open detect a plaintext `db_path`; if it is newer than `.enc` or `.enc` is absent, migrate it through the SQLCipher path and delete `db_path`/`-wal`/`-shm` after verified migration (quarantine only on failure or as encrypted copy); otherwise quarantine/remove it; assert absence. Retire or rewrite `migrate_plaintext_to_encrypted` (its `iterdump()` script path is slow and lossy for WAL) and test both branches.
- **Lock scope:** every successful `connect()` holds `LOCK_SH` on `<enc_path>.lock` for the connection lifetime; `rotate_key`/`restore`/legacy migration take `LOCK_EX` and fail closed while any shared holder exists. SQLite's own locks do not stop an open connection writing an unlinked inode. Document that non-module SQLite clients bypass the lock. Add a two-process concurrent-open test. `rotate_key`/`restore` must first checkpoint and close the instance's own connection (releasing its `LOCK_SH`), then acquire `LOCK_EX` non-blocking, re-verify no other holder, export/replace, and reopen under `LOCK_SH`; test rotating the sole open instance.
- **Safe migration order:** before replacing, hardlink or copy+fsync the old ciphertext to `.fernet.bak` (0600) so `enc_path` always exists; then `os.replace` a fresh unique `.enc.new`. On open, refuse/require recovery if `enc_path` is absent while `.enc.new`/`.fernet.bak` exists. Checkpoint/close the old connection before deleting stale `-wal`/`-shm`; create unique export temp files per attempt and clean stale `.enc.new` under the lock.
- **Crypto/API correctness:** assert `PRAGMA cipher_version` starts with `4.`; translate `sqlcipher3` exceptions to `EncryptionKeyError` with no SQL text/key leakage; use `sqlcipher3.Row` (not `sqlite3.Row`) for named access; catch `sqlcipher3.DatabaseError` in `_VERIFY_ERRORS`/`verify_encrypted_database`; `connection` is a property; `verify_integrity()` is async; `cipher_integrity_check` success is an empty rowset. Retain the 32-char key minimum or document its replacement; use bound `ATTACH ... KEY ?` instead of literal key interpolation; `PRAGMA rekey` cannot run in a transaction and requires exclusive access (WAL on an idle connection is supported); set the destination key before `src.backup(dest)`; restore verifies the backup opens and passes integrity before replacing `enc_path` and keeps a `.bak`.
- **File modes and temp residue:** create `.enc`, `-wal`, `-shm`, `.lock`, `.new` as 0600 and parent dir 0700; deterministic plaintext temp name `<enc>.migrate.<pid>.tmp` in the same dir with `O_CREAT|O_EXCL|O_NOFOLLOW` 0600, unlinked in `finally`, stale anchored temp files removed under the lock on open. Document SIGKILL/APFS backup limitations.
- **`.fernet.bak` deletion:** delete it inside the same locked open after the post-rename key-check read succeeds (log `encrypted-sqlite.legacy-backup-removed`; test absence; optional bounded opt-out). Backup copies created by `backup()` are 0600 and share the DB's deletion boundary.
- **`require_encryption=False`:** opens legacy plaintext `db_path` with stdlib `sqlite3` only when `enc_path` is absent; when `enc_path` exists it uses SQLCipher. State this explicitly.
- **Health:** no `/health` change; the storage health probe reads `kv_store` only. Rollback signal is `encrypted-sqlite.open-failed`/`.key-rejected` logs plus caller exception.
- **`require_encryption=False`:** with an existing `.enc` and no key, raise `EncryptionKeyError` (never open plaintext); only an absent `.enc` with legacy plaintext uses stdlib `sqlite3`.
- **Packaging note:** `sqlcipher3 0.7.0` cp314 wheels exist for macOS x86_64/arm64/universal2.

## 4. Alternatives considered

- **Keep Fernet, fix the docstring and temp handling**: removes the
  mislabel and some crash leakage, but still cannot claim page-level
  encryption, cannot rotate keys without rewriting, and whole-file
  conversion is O(size). Rejected.
- **Rewrite the whole-file wrapper with real AES-256-GCM**: fixes the
  primitive/label but not the plaintext-while-open, WAL, or concurrency
  problems. Rejected as the core fix.
- **OS-level disk encryption only (FileVault)**: protects the disk but
  not ad-hoc copies; the module exists for per-database application
  encryption. Rejected.

## 5. Acceptance checks

- `uv run pytest tests/unit/test_storage_encrypted_sqlite.py tests/integration/test_encrypted_sqlite.py -q`
  — round-trip, wrong key fails closed, no `.db`/`-wal`/`-shm` plaintext
  file exists while connected, `verify_integrity()`, backup/restore and
  pool behavior pass. Added named tests:
  `test_migration_removes_stale_wal_shm`,
  `test_concurrent_connect_migrates_once`,
  `test_rotate_key_refuses_open_connection`.
- `uv run pytest tests/integration/mcp/test_health_aggregator.py -q`
  — existing health behavior stays unchanged (no health changes in this
  plan).
- A named migration test opens a legacy Fernet `.enc` fixture with
  `EncryptedSQLite`, asserts SQLCipher open succeeds, the legacy backup
  is absent after verified migration unless explicit opt-out (`*.fernet.bak`), and no temp plaintext file remains.
- A named rotation test rotates the key, reopens with the new key, and
  asserts the old key raises `EncryptionKeyError`.
- `rg -n 'AES-256-GCM' mahavishnu/storage/encrypted_sqlite.py` and
  `rg -n 'fernet' mahavishnu/storage/encrypted_sqlite.py` return only
  legacy-migration helper references / no current-path claims; the
  architecture doc row is corrected.

## 6. Traceability

- Plan: `docs/plans/2026-12-27-sqlcipher-encrypted-sqlite.md`
- Requirements: `REQ-SQLCIPHER-001` … `REQ-SQLCIPHER-004` (declared in
  the plan frontmatter).
- Related: `tests/integration/test_encrypted_sqlite.py`,
  `mahavishnu/core/health_aggregator.py`,
  `mahavishnu/storage/encrypted_sqlite.py`.
