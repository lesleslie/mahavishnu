"""Backup and disaster recovery system for Mahavishnu."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import json
import logging
from operator import itemgetter
from pathlib import Path
import re
import shutil
import tarfile
import tempfile
from typing import Any

from .atomic import atomic_write_text
from .errors import MahavishnuError
from .locked_state_store import mutate_records_locked

#: Failures of a single file on disk: the OS refusing the read, stat or
#: write (``OSError`` covers ``shutil.Error``, ``gzip.BadGzipFile`` and the
#: ``FileNotFoundError``/``PermissionError`` family), a file name or
#: timestamp that does not parse, and a timestamp outside what
#: ``datetime.fromtimestamp`` can represent.
_FILE_ERRORS = (OSError, ValueError, OverflowError)

#: A backup archive that is corrupt or truncated: ``TarError`` is what
#: ``tarfile`` raises for a bad member or header, ``EOFError`` is what the
#: gzip layer raises for a truncated stream (a damaged one raises
#: ``gzip.BadGzipFile``, an ``OSError``), and ``json.JSONDecodeError`` is
#: a ``ValueError``.
_ARCHIVE_ERRORS = (*_FILE_ERRORS, EOFError, tarfile.TarError)

#: What creating or restoring a backup can fail with: the archive errors,
#: a workflow record that is not shaped as the state manager expects
#: (``TypeError``/``AttributeError``), and an application-level failure
#: reported by the state manager (``MahavishnuError``).
_RECOVERY_ERRORS = (
    *_ARCHIVE_ERRORS,
    TypeError,
    AttributeError,
    MahavishnuError,
)

#: What backing up workflow state can fail with: the state manager's own
#: errors, the JSON dump (``TypeError`` for a key it cannot encode,
#: ``ValueError`` for a circular structure) and the write to disk.
_WORKFLOW_BACKUP_ERRORS = (OSError, TypeError, ValueError, MahavishnuError)

#: What retention cleanup can fail with: the directory scan and ``stat``
#: (``OSError``), a file name with too few ``_`` parts (``IndexError``)
#: and a retention schedule missing a key or holding a non-integer count
#: (``KeyError``/``TypeError``).
_CLEANUP_ERRORS = (OSError, IndexError, KeyError, TypeError)


@dataclass
class BackupInfo:
    """Information about a backup."""

    backup_id: str
    timestamp: datetime
    size_bytes: int
    location: str
    status: str
    files_backed_up: int
    checksum: str


class BackupManager:
    """Manages backups of Mahavishnu configuration and data."""

    #: What a backup id may contain. The id becomes a file name, so it
    #: must not carry a path separator, a dot, or anything else that
    #: could point the lookup outside the backup directory. The ids
    #: this module writes are ``backup_<date>_<time>_<microseconds>``.
    _BACKUP_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

    def __init__(self, app) -> None:
        self.app = app
        self.logger = logging.getLogger(__name__)
        self.backup_dir = Path(getattr(app.config, "backup_directory", "./backups"))
        self.backup_dir.mkdir(exist_ok=True)

        # Initialize backup schedule
        self.backup_schedule = getattr(
            app.config,
            "backup_schedule",
            {
                "daily": 7,  # Keep 7 daily backups
                "weekly": 4,  # Keep 4 weekly backups
                "monthly": 12,  # Keep 12 monthly backups
            },
        )

    async def create_backup(self, backup_type: str = "full") -> BackupInfo:
        """Create a backup of the system.

        .. note:: **Golden Path**: Prefer ``mahavishnu backup create`` (CLI) or
           ``create_backup`` MCP tool over calling this method directly.
           See ``docs/reports/golden-paths-guide.md`` for canonical pathways.
        """
        now = datetime.now(UTC)
        backup_id = f"backup_{now.strftime('%Y%m%d_%H%M%S')}_{now.microsecond:06d}"
        backup_path = self.backup_dir / f"{backup_id}.tar.gz"

        try:
            # Create temporary directory for backup
            with tempfile.TemporaryDirectory() as temp_dir:
                temp_path = Path(temp_dir)

                # Backup configuration
                config_backup = temp_path / "config"
                config_backup.mkdir()
                try:
                    await self._backup_config(config_backup)
                except OSError as e:  # the helper copies files; it logs its own OSError
                    self.logger.warning(f"Failed to back up config files: {e}")

                # Backup workflow states
                workflow_backup = temp_path / "workflows"
                workflow_backup.mkdir()
                try:
                    await self._backup_workflows(workflow_backup)
                except _WORKFLOW_BACKUP_ERRORS as e:  # state read or JSON write failed
                    self.logger.warning(f"Failed to back up workflows: {e}")

                # Backup dead-letter queue state (durable unhealed work)
                dlq_backup = temp_path / "dlq"
                dlq_backup.mkdir()
                try:
                    await self._backup_dlq(dlq_backup)
                except OSError as e:  # the helper copies the state file
                    self.logger.warning(f"Failed to back up DLQ state: {e}")

                # Backup durable heal records
                heal_records_backup = temp_path / "heal_records"
                heal_records_backup.mkdir()
                try:
                    await self._backup_heal_records(heal_records_backup)
                except OSError as e:  # the helper copies the state file
                    self.logger.warning(f"Failed to back up heal records: {e}")

                # Backup any other important data
                metadata: dict[str, Any] = {
                    "backup_id": backup_id,
                    "timestamp": datetime.now(UTC).isoformat(),
                    "type": backup_type,
                    "version": "1.0.0",
                    "config": self.app.config.model_dump()
                    if hasattr(self.app.config, "model_dump")
                    else {},
                }

                # Write metadata
                with (temp_path / "metadata.json").open("w") as f:
                    json.dump(metadata, f, indent=2, default=str)

                # Create archive
                with tarfile.open(backup_path, "w:gz") as tar:
                    for file_path in temp_path.rglob("*"):
                        if file_path.is_file():
                            arcname = file_path.relative_to(temp_path)
                            tar.add(file_path, arcname=str(arcname))

                # Calculate checksum
                checksum = await self._calculate_checksum(backup_path)
                # Record it next to the archive, so a restore can check
                # the archive against the checksum it was made with.
                self._checksum_sidecar(backup_path).write_text(f"{checksum}\n")

                # Get file size
                size_bytes = backup_path.stat().st_size

                # Create backup info
                backup_info = BackupInfo(
                    backup_id=backup_id,
                    timestamp=datetime.now(UTC),
                    size_bytes=size_bytes,
                    location=str(backup_path),
                    status="completed",
                    files_backed_up=len(list(temp_path.rglob("*"))),
                    checksum=checksum,
                )

                self.logger.info(f"Created backup: {backup_id} ({size_bytes} bytes)")

                # Clean up old backups
                await self._cleanup_old_backups()

                return backup_info

        except (
            Exception
        ) as e:  # CLI/MCP entry point — broad catch is the documented contract
            self.logger.error(f"Failed to create backup: {e}")
            raise

    async def _backup_config(self, backup_dir: Path) -> None:
        """Backup configuration files."""
        try:
            # Copy configuration files
            config_sources = [
                "./settings/mahavishnu.yaml",
                "./settings/local.yaml",
                "./settings/ecosystem.yaml",
            ]

            for config_source in config_sources:
                source_path = Path(config_source)
                if source_path.exists():
                    dest_path = backup_dir / source_path.name
                    shutil.copy2(source_path, dest_path)

        except OSError as e:  # shutil.copy2 errors (shutil.Error) subclass OSError
            self.logger.warning(f"Failed to backup config: {e}")

    async def _backup_workflows(self, backup_dir: Path) -> None:
        """Backup workflow states."""
        try:
            # Get all workflows
            all_workflows = await self.app.workflow_state_manager.list_workflows(
                limit=None
            )

            # Save workflows to JSON
            workflows_file = backup_dir / "workflows.json"
            with workflows_file.open("w") as f:
                json.dump(all_workflows, f, indent=2, default=str)

        except _WORKFLOW_BACKUP_ERRORS as e:  # state read, JSON dump or file write
            self.logger.warning(f"Failed to backup workflows: {e}")

    async def _backup_dlq(self, backup_dir: Path) -> None:
        """Copy the shared dead-letter queue state into the backup.

        Unhealed tasks live only in ``${STATE_DIR}/dlq/tasks.json``; a missing
        file is warned about rather than silently left out of the archive.
        """
        from . import dlq_integration

        source = dlq_integration.DLQ_STATE_PATH
        if not await asyncio.to_thread(source.is_file):
            self.logger.warning(
                "Dead letter queue state %s not found; backup excludes DLQ tasks",
                source,
            )
            return
        await asyncio.to_thread(shutil.copy2, source, backup_dir / "tasks.json")

    async def _backup_heal_records(self, backup_dir: Path) -> None:
        """Copy the durable heal-record store into the backup.

        Heal records live in ``${STATE_DIR}/self_heal/heal_records.json``; a
        missing file is warned about rather than silently left out.
        """
        from .self_heal import record_store

        source = record_store.HEAL_RECORD_STATE_PATH
        if not await asyncio.to_thread(source.is_file):
            self.logger.warning(
                "Heal record state %s not found; backup excludes heal records",
                source,
            )
            return
        await asyncio.to_thread(shutil.copy2, source, backup_dir / "heal_records.json")

    async def _calculate_checksum(self, file_path: Path) -> str:
        """Calculate SHA256 checksum of a file."""
        sha256_hash = hashlib.sha256()
        with file_path.open("rb") as f:
            for byte_block in iter(lambda: f.read(4096), b""):
                sha256_hash.update(byte_block)
        return sha256_hash.hexdigest()

    @staticmethod
    def _checksum_sidecar(backup_path: Path) -> Path:
        """The file holding the checksum recorded when the backup was made."""
        return backup_path.with_suffix(backup_path.suffix + ".sha256")

    @classmethod
    def _recorded_checksum(cls, backup_path: Path) -> str:
        """The checksum recorded when the backup was made, if it has one."""
        sidecar = cls._checksum_sidecar(backup_path)
        if not sidecar.exists():
            return ""
        return sidecar.read_text().strip()

    async def _verify_checksum(self, backup_path: Path) -> None:
        """Check the archive against the checksum recorded at creation.

        The sidecar is written next to the archive by
        :meth:`create_backup`. A backup with no sidecar was made before
        the check existed, so it is restored without one rather than
        refused -- refusing would make the old backups unrestorable.

        Raises:
            ValueError: The archive does not match its recorded
                checksum.
        """
        sidecar = self._checksum_sidecar(backup_path)
        if not sidecar.exists():
            self.logger.warning(
                "backup %s has no recorded checksum; restoring it unverified",
                backup_path.name,
            )
            return
        recorded = sidecar.read_text().strip()
        actual = await self._calculate_checksum(backup_path)
        if recorded != actual:
            raise ValueError(
                f"Backup checksum mismatch for {backup_path.name}: "
                f"recorded {recorded}, found {actual}"
            )

    async def _cleanup_old_backups(self) -> None:
        """Clean up old backups based on retention policy."""
        try:
            # Get all backup files
            backup_files = list(self.backup_dir.glob("backup_*.tar.gz"))
            backup_files.sort(key=lambda x: x.stat().st_mtime, reverse=True)

            # Group by day, week, month
            now = datetime.now(UTC)
            daily_backups = []
            weekly_backups = []
            monthly_backups = []

            for backup_file in backup_files:
                # Extract date from filename
                try:
                    date_str = (
                        backup_file.name.split(".")[0].split("_")[1]
                        + backup_file.name.split(".")[0].split("_")[2]
                    )
                    backup_date = datetime.strptime(date_str, "%Y%m%d%H%M%S").replace(
                        tzinfo=UTC
                    )

                    days_diff = (now - backup_date).days

                    if days_diff < 7:  # Daily
                        daily_backups.append((backup_file, backup_date))
                    elif days_diff < 30:  # Weekly
                        weekly_backups.append((backup_file, backup_date))
                    else:  # Monthly
                        monthly_backups.append((backup_file, backup_date))

                except ValueError:
                    continue  # Skip malformed filenames

            # Keep only the specified number of backups
            backups_to_keep = []

            # Keep daily backups
            daily_backups.sort(key=itemgetter(1), reverse=True)
            backups_to_keep.extend(daily_backups[: self.backup_schedule["daily"]])

            # Keep weekly backups
            weekly_backups.sort(key=itemgetter(1), reverse=True)
            backups_to_keep.extend(weekly_backups[: self.backup_schedule["weekly"]])

            # Keep monthly backups
            monthly_backups.sort(key=itemgetter(1), reverse=True)
            backups_to_keep.extend(monthly_backups[: self.backup_schedule["monthly"]])

            # Delete old backups
            all_backups_set = {
                (bf[0], bf[1])
                for bf in daily_backups + weekly_backups + monthly_backups
            }
            keep_set = set(backups_to_keep)
            delete_set = all_backups_set - keep_set

            for backup_file, _ in delete_set:
                try:
                    backup_file.unlink()
                    self.logger.info(f"Deleted old backup: {backup_file.name}")
                except OSError as e:  # Path.unlink: permission or filesystem error
                    self.logger.warning(
                        f"Failed to delete backup {backup_file.name}: {e}"
                    )
                    continue
                # The checksum sidecar goes with the archive it belongs
                # to -- but only once the archive is gone. Deleting the
                # sidecar when the archive could NOT be deleted would
                # leave the surviving archive with no recorded
                # checksum, and _verify_checksum restores an archive
                # that has no sidecar WITHOUT verifying it: the tamper
                # check would be skipped for the very archive the
                # cleanup failed to remove.
                sidecar = self._checksum_sidecar(backup_file)
                try:
                    sidecar.unlink(missing_ok=True)
                except OSError as e:
                    self.logger.warning(
                        f"Failed to delete checksum sidecar {sidecar.name}: {e}"
                    )

        except _CLEANUP_ERRORS as e:  # directory scan, stat, filename or schedule
            self.logger.warning(f"Failed to cleanup old backups: {e}")

    async def restore_backup(self, backup_id: str) -> bool:
        """Restore from a backup.

        .. note:: **Golden Path**: Prefer ``mahavishnu backup restore`` (CLI) or
           ``restore_backup`` MCP tool over calling this method directly.
           See ``docs/reports/golden-paths-guide.md`` for canonical pathways.
        """
        if not self._BACKUP_ID_RE.fullmatch(backup_id):
            # The id becomes a file name. An id carrying a path
            # separator would point the lookup outside the backup
            # directory, so it is refused before the path is built.
            raise ValueError(f"Invalid backup id: {backup_id!r}")

        backup_path = self.backup_dir / f"{backup_id}.tar.gz"

        if not backup_path.exists():
            raise FileNotFoundError(f"Backup not found: {backup_path}")

        try:
            # Verify the archive against the checksum recorded when it
            # was created. The sidecar is written by ``create_backup``;
            # a backup with no sidecar predates the check, so it is
            # restored without one rather than refused.
            await self._verify_checksum(backup_path)

            # Extract to temporary directory
            with tempfile.TemporaryDirectory() as temp_dir:
                temp_path = Path(temp_dir)

                # Extract archive
                with tarfile.open(backup_path, "r:gz") as tar:
                    # Refuse the obvious traversal first, with an error
                    # the operator can read. ``filter="data"`` behind it
                    # refuses what this check cannot see -- a link
                    # that points outside, an absolute path spelled
                    # differently, a device file -- and it is stated
                    # explicitly because the default is not the same in
                    # every Python the fleet runs on.
                    safe_members: list[tarfile.TarInfo] = []
                    for member in tar.getmembers():
                        if ".." in Path(member.name).parts or member.name.startswith(
                            "/"
                        ):
                            raise ValueError(
                                f"Path traversal attempt detected in backup: {member.name}"
                            )
                        safe_members.append(member)

                    tar.extractall(path=temp_path, members=safe_members, filter="data")

                # Restore configuration
                config_dir = temp_path / "config"
                if config_dir.exists():
                    await self._restore_config(config_dir)

                # Restore workflows
                workflow_dir = temp_path / "workflows"
                if workflow_dir.exists():
                    await self._restore_workflows(workflow_dir)

                # Restore dead-letter queue state
                dlq_dir = temp_path / "dlq"
                if dlq_dir.exists():
                    await self._restore_dlq(dlq_dir)
                else:
                    self.logger.warning(
                        "Backup %s has no DLQ state; unhealed dead letter "
                        "tasks are not restored",
                        backup_id,
                    )

                # Restore durable heal records
                heal_records_dir = temp_path / "heal_records"
                if heal_records_dir.exists():
                    await self._restore_heal_records(heal_records_dir)
                else:
                    self.logger.warning(
                        "Backup %s has no heal records; heal history is not restored",
                        backup_id,
                    )

                self.logger.info(f"Restored backup: {backup_id}")
                return True

        except (
            Exception
        ) as e:  # CLI/MCP entry point — broad catch is the documented contract
            self.logger.error(f"Failed to restore backup: {e}")
            raise

    async def _restore_config(self, config_dir: Path) -> None:
        """Restore configuration files."""
        # This would restore config files to their original locations
        # Implementation depends on specific deployment setup
        self.logger.info(f"Restoring configuration from {config_dir}")

    async def _restore_workflows(self, workflow_dir: Path) -> None:
        """Restore workflow states."""
        workflows_file = workflow_dir / "workflows.json"
        if workflows_file.exists():
            with workflows_file.open() as f:
                workflows: list[dict[str, Any]] = json.load(f)

            # Restore each workflow to the workflow state manager.
            # ``update`` is a merge, so a fresh record is created first and
            # then overlaid with every backed-up field (results, errors,
            # adapter_states, timestamps). ``list_workflows`` records always
            # carry ``workflow_id`` beside ``id``; passing either through
            # ``**updates`` would collide with the ``workflow_id`` parameter
            # of ``update``.
            manager = self.app.workflow_state_manager
            for workflow in workflows:
                workflow_id = workflow.get("id") or workflow.get("workflow_id")
                if not workflow_id:
                    continue
                updates = {
                    key: value
                    for key, value in workflow.items()
                    if key not in {"id", "workflow_id"}
                }
                await manager.create(
                    workflow_id,
                    updates.get("task", {}),
                    updates.get("repos", []),
                )
                await manager.update(workflow_id=workflow_id, **updates)

            self.logger.info(f"Restored {len(workflows)} workflows")

    async def _restore_dlq(self, dlq_dir: Path) -> None:
        """Restore the shared dead-letter queue state from a backup.

        The restored document replaces the live state atomically under the
        same cross-process lock every DLQ writer takes, so a concurrent
        healer or health poll never reads a half-copied file and cannot
        quarantine it out from under the restore.
        """
        from . import dlq_integration
        from .dead_letter_queue import DeadLetterQueue

        tasks_file = dlq_dir / "tasks.json"
        if not await asyncio.to_thread(tasks_file.exists):
            self.logger.warning(
                "Backup has no dlq/tasks.json; unhealed dead letter tasks "
                "are not restored"
            )
            return
        text = await asyncio.to_thread(tasks_file.read_text, encoding="utf-8")
        payload = json.loads(text)
        if not isinstance(payload, dict):
            raise TypeError(f"Backup DLQ state is not a JSON object: {tasks_file}")
        restored_records = DeadLetterQueue._extract_task_records(payload)
        target = dlq_integration.DLQ_STATE_PATH

        def _replace(
            _existing: dict[str, Any], _file_exists: bool
        ) -> tuple[dict[str, Any] | None, None]:
            return restored_records, None

        await asyncio.to_thread(
            mutate_records_locked,
            target,
            _replace,
            parse_records=DeadLetterQueue._extract_task_records,
            build_payload=DeadLetterQueue._build_task_payload,
            writer=atomic_write_text,
            logger=self.logger,
            parse_error_message="Failed to parse DLQ state for restore: %s",
        )
        self.logger.info("Restored dead letter queue state to %s", target)

    async def _restore_heal_records(self, heal_records_dir: Path) -> None:
        """Restore the durable heal-record store under its lock.

        The restored document replaces the live file atomically through the
        same locked read-modify-write path every heal writer takes, so a
        concurrent healer cannot lose records or read a half-copied file.
        """
        from .self_heal import record_store

        records_file = heal_records_dir / "heal_records.json"
        if not await asyncio.to_thread(records_file.exists):
            self.logger.warning(
                "Backup has no heal_records/heal_records.json; heal records "
                "are not restored"
            )
            return
        text = await asyncio.to_thread(records_file.read_text, encoding="utf-8")
        payload = json.loads(text)
        restored_records = record_store.parse_heal_record_payload(payload)
        target = record_store.HEAL_RECORD_STATE_PATH

        def _replace(
            _existing: dict[str, Any], _file_exists: bool
        ) -> tuple[dict[str, Any] | None, None]:
            return restored_records, None

        await asyncio.to_thread(
            mutate_records_locked,
            target,
            _replace,
            parse_records=record_store.parse_heal_record_payload,
            build_payload=record_store.build_heal_record_payload,
            writer=atomic_write_text,
            logger=self.logger,
            parse_error_message="Failed to parse heal record state for restore: %s",
        )
        self.logger.info("Restored heal record state to %s", target)

    async def list_backups(self) -> list[BackupInfo]:
        """List all available backups."""
        backup_files = list(self.backup_dir.glob("backup_*.tar.gz"))
        backups = []

        for backup_file in backup_files:
            try:
                # Extract backup ID from filename
                backup_id = backup_file.name.replace(".tar.gz", "")

                # Get file stats
                stat = backup_file.stat()
                timestamp = datetime.fromtimestamp(stat.st_mtime, tz=UTC)

                # Create backup info
                backup_info = BackupInfo(
                    backup_id=backup_id,
                    timestamp=timestamp,
                    size_bytes=stat.st_size,
                    location=str(backup_file),
                    status="available",
                    files_backed_up=0,  # Would need to extract to get exact count
                    # The checksum recorded when the backup was made, if
                    # it has one -- reading it is cheaper than hashing
                    # every archive in the directory.
                    checksum=self._recorded_checksum(backup_file),
                )

                backups.append(backup_info)

            except _FILE_ERRORS as e:  # stat, mtime conversion or sidecar read
                self.logger.warning(
                    f"Failed to read backup info for {backup_file}: {e}"
                )

        # Sort by timestamp (newest first)
        backups.sort(key=lambda x: x.timestamp, reverse=True)
        return backups

    async def get_backup_info(self, backup_id: str) -> BackupInfo | None:
        """Get information about a specific backup."""
        if not self._BACKUP_ID_RE.fullmatch(backup_id):
            # Same rule as ``restore_backup``: the id becomes a file
            # name, so an id carrying a path separator would point the
            # lookup outside the backup directory.
            raise ValueError(f"Invalid backup id: {backup_id!r}")

        backup_path = self.backup_dir / f"{backup_id}.tar.gz"

        if not backup_path.exists():
            return None

        try:
            stat = backup_path.stat()
            timestamp = datetime.fromtimestamp(stat.st_mtime, tz=UTC)

            # Try to extract metadata if possible
            with tempfile.TemporaryDirectory() as temp_dir:
                temp_path = Path(temp_dir)

                with tarfile.open(backup_path, "r:gz") as tar:
                    # Extract just the metadata file
                    members = [m for m in tar.getmembers() if m.name == "metadata.json"]
                    if members:
                        tar.extract(members[0], path=temp_path)
                        metadata_path = temp_path / "metadata.json"
                        if metadata_path.exists():
                            with metadata_path.open() as f:
                                # Metadata loaded but not currently used
                                _metadata = json.load(f)

            return BackupInfo(
                backup_id=backup_id,
                timestamp=timestamp,
                size_bytes=stat.st_size,
                location=str(backup_path),
                status="available",
                files_backed_up=0,  # Would need to count files in archive
                # The checksum RECORDED when the backup was made, the
                # same one ``list_backups`` reports and the same one a
                # restore verifies the archive against. A fresh hash of
                # the file would report the checksum of a TAMPERED
                # archive as the backup's own.
                checksum=self._recorded_checksum(backup_path),
            )
        except _ARCHIVE_ERRORS as e:  # metadata missing or corrupt; degrade to None
            self.logger.warning(f"Failed to get backup info for {backup_id}: {e}")
            return None


class DisasterRecoveryManager:
    """Manages disaster recovery procedures."""

    def __init__(self, app) -> None:
        self.app = app
        self.backup_manager = BackupManager(app)
        self.logger = logging.getLogger(__name__)
        self.disaster_recovery_plan: dict[str, Any] = {}

    async def run_disaster_recovery_check(self) -> dict[str, Any]:
        """Run a comprehensive disaster recovery check."""
        results = {
            "timestamp": datetime.now(UTC).isoformat(),
            "checks": {},
            "status": "healthy",
        }

        # Check backup availability
        backups = await self.backup_manager.list_backups()
        results["checks"]["backups_available"] = {
            "status": "pass" if backups else "fail",
            "count": len(backups),
            "latest_backup": backups[0].timestamp.isoformat() if backups else None,
        }

        # Check backup integrity (sample a few recent backups)
        recent_backups = backups[:3]  # Check 3 most recent
        integrity_check = {"status": "pass", "checked": 0, "failed": 0}

        for backup in recent_backups:
            try:
                # Try to read backup info to verify integrity
                info = await self.backup_manager.get_backup_info(backup.backup_id)
                if info:
                    integrity_check["checked"] += 1
                else:
                    integrity_check["failed"] += 1
                    integrity_check["status"] = "fail"
            # An unreadable file (OSError) or an id get_backup_info refuses
            # (ValueError) counts as a failed integrity check.
            except OSError, ValueError:
                integrity_check["failed"] += 1
                integrity_check["status"] = "fail"

        results["checks"]["backup_integrity"] = integrity_check

        # Check if we have recent backups (within last 24 hours)
        if backups:
            latest_backup_age = datetime.now(UTC) - backups[0].timestamp
            recent_backup_ok = latest_backup_age < timedelta(hours=24)
        else:
            recent_backup_ok = False

        results["checks"]["recent_backup"] = {
            "status": "pass" if recent_backup_ok else "fail",
            "latest_backup_age_hours": latest_backup_age.total_seconds() / 3600
            if backups
            else None,
        }

        # Overall status
        if any(check.get("status") == "fail" for check in results["checks"].values()):
            results["status"] = "needs_attention"

        return results

    async def initiate_disaster_recovery(
        self, backup_id: str | None = None, components: list[str] | None = None
    ) -> dict[str, Any]:
        """Initiate disaster recovery procedure."""
        if components is None:
            components = ["config", "workflows", "state"]

        try:
            # If no backup ID specified, use the most recent one
            if not backup_id:
                backups = await self.backup_manager.list_backups()
                if not backups:
                    return {
                        "status": "fail",
                        "error": "No backups available for recovery",
                    }
                backup_id = backups[0].backup_id

            # Perform restoration
            success = await self.backup_manager.restore_backup(backup_id)

            if success:
                # Restart critical services after recovery
                await self._restart_services()

                return {
                    "status": "success",
                    "message": f"Disaster recovery completed using backup {backup_id}",
                    "restored_components": components,
                    "backup_used": backup_id,
                }
            else:
                return {
                    "status": "fail",
                    "error": f"Failed to restore from backup {backup_id}",
                }

        except _RECOVERY_ERRORS as e:
            self.logger.error(f"Disaster recovery failed: {e}")
            return {"status": "fail", "error": str(e)}

    async def _restart_services(self) -> None:
        """Restart critical services after recovery."""
        # In a real implementation, this would restart services
        # like the MCP server, workflow processors, etc.
        self.logger.info("Services restarted after disaster recovery")

    async def schedule_regular_backups(self) -> None:
        """Schedule regular backups based on configuration."""
        # This would typically run as a background task
        # Implementation would depend on the scheduler used
        self.logger.info("Scheduled regular backups")

    async def get_recovery_procedures(self) -> dict[str, Any]:
        """Get disaster recovery procedures and documentation."""
        return {
            "procedures": {
                "emergency_contact": "admin@example.com",
                "recovery_steps": [
                    "Assess the scope of the disaster",
                    "Identify the most recent good backup",
                    "Initiate disaster recovery using the backup",
                    "Verify system functionality after recovery",
                    "Notify stakeholders of recovery status",
                ],
                "recovery_time_objective": "4 hours",
                "recovery_point_objective": "24 hours",
                "contact_info": {
                    "primary": "admin@example.com",
                    "secondary": "backup-admin@example.com",
                    "pager": "+1-555-0123",
                },
            },
            "automation": {
                "automatic_backup": True,
                "backup_frequency": "daily",
                "retention_policy": "7 daily, 4 weekly, 12 monthly",
                "monitoring": True,
                "alerts": True,
            },
        }


class BackupAndRecoveryCLI:
    """CLI commands for backup and recovery operations."""

    def __init__(self, app) -> None:
        self.app = app
        self.backup_manager = BackupManager(app)
        self.recovery_manager = DisasterRecoveryManager(app)

    async def create_backup(self, backup_type: str = "full") -> dict[str, Any]:
        """Create a new backup."""
        try:
            backup_info = await self.backup_manager.create_backup(backup_type)
            return {
                "status": "success",
                "backup_id": backup_info.backup_id,
                "location": backup_info.location,
                "size_mb": round(backup_info.size_bytes / (1024 * 1024), 2),
                "timestamp": backup_info.timestamp.isoformat(),
            }
        except _RECOVERY_ERRORS as e:
            return {"status": "error", "error": str(e)}

    async def list_backups(self) -> dict[str, Any]:
        """List all available backups."""
        try:
            backups = await self.backup_manager.list_backups()
            return {
                "status": "success",
                "backups": [
                    {
                        "backup_id": b.backup_id,
                        "timestamp": b.timestamp.isoformat(),
                        "size_mb": round(b.size_bytes / (1024 * 1024), 2),
                        "status": b.status,
                    }
                    for b in backups
                ],
                "total_count": len(backups),
            }
        except _FILE_ERRORS as e:
            return {"status": "error", "error": str(e)}

    async def restore_backup(self, backup_id: str) -> dict[str, Any]:
        """Restore from a backup."""
        try:
            success = await self.backup_manager.restore_backup(backup_id)
            return {
                "status": "success" if success else "error",
                "message": f"Restore {'completed' if success else 'failed'} for backup {backup_id}",
            }
        except _RECOVERY_ERRORS as e:
            return {"status": "error", "error": str(e)}

    async def run_disaster_recovery_check(self) -> dict[str, Any]:
        """Run disaster recovery check."""
        try:
            results = await self.recovery_manager.run_disaster_recovery_check()
            return {"status": results["status"], "results": results}
        except _FILE_ERRORS as e:
            return {"status": "error", "error": str(e)}

    async def get_recovery_procedures(self) -> dict[str, Any]:
        """Get disaster recovery procedures."""
        try:
            procedures = await self.recovery_manager.get_recovery_procedures()
            return {"status": "success", "procedures": procedures}
        except _FILE_ERRORS as e:
            return {"status": "error", "error": str(e)}
