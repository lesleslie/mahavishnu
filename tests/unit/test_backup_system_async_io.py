"""Regression tests for the async file I/O in ``monitoring/backup_system.py``.

The module's async paths read and write JSON/SQL files through
``asyncio.to_thread`` so they never block the event loop (ASYNC230).
These tests pin the behaviour those offloaded helpers replaced.
"""

from __future__ import annotations

from datetime import UTC, datetime
import importlib.util
import json
from pathlib import Path
import sys
import types

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def backup_system(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Load ``monitoring/backup_system.py`` without the apscheduler dependency."""
    apscheduler = types.ModuleType("apscheduler")
    apscheduler.__path__ = []
    schedulers = types.ModuleType("apscheduler.schedulers")
    schedulers.__path__ = []
    asyncio_scheduler = types.ModuleType("apscheduler.schedulers.asyncio")
    asyncio_scheduler.AsyncIOScheduler = type(
        "AsyncIOScheduler", (), {"running": False}
    )
    monkeypatch.setitem(sys.modules, "apscheduler", apscheduler)
    monkeypatch.setitem(sys.modules, "apscheduler.schedulers", schedulers)
    monkeypatch.setitem(
        sys.modules, "apscheduler.schedulers.asyncio", asyncio_scheduler
    )

    module_path = REPO_ROOT / "monitoring" / "backup_system.py"
    spec = importlib.util.spec_from_file_location(
        "_monitoring_backup_system_under_test", module_path
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


async def test_backup_workflow_states_writes_json(
    backup_system: types.ModuleType, tmp_path: Path
) -> None:
    manager = backup_system.EcosystemBackupManager(tmp_path / "backups")
    backup_dir = manager.backup_base_dir / "backup_test"
    backup_dir.mkdir()

    assert await manager._backup_workflow_states(backup_dir) == "workflows.json"

    payload = json.loads((backup_dir / "workflows.json").read_text())
    assert payload["workflows"] == []
    assert payload["note"] == "Workflow state export to be implemented"


async def test_verify_database_backup_reads_sql_dump(
    backup_system: types.ModuleType, tmp_path: Path
) -> None:
    manager = backup_system.EcosystemBackupManager(tmp_path / "backups")
    backup_dir = manager.backup_base_dir / "backup_test"
    backup_dir.mkdir()

    dump = backup_dir / "test.sql"
    dump.write_text(
        "CREATE TABLE items (id INTEGER);\n" + "INSERT INTO items VALUES (1);\n" * 10
    )
    config = backup_system.DatabaseBackupConfig(name="test", db_path=str(dump))
    await manager._verify_database_backup(dump, config)

    small_dump = backup_dir / "small.sql"
    small_dump.write_text("CREATE TABLE items (id INTEGER);\n")
    with pytest.raises(ValueError, match="empty or too small"):
        await manager._verify_database_backup(small_dump, config)


async def test_create_archive_verify_and_list_roundtrip(
    backup_system: types.ModuleType, tmp_path: Path
) -> None:
    manager = backup_system.EcosystemBackupManager(tmp_path / "backups")
    backup_dir = manager.backup_base_dir / "backup_roundtrip"
    backup_dir.mkdir()
    (backup_dir / "payload.txt").write_text("data")

    metadata = backup_system.BackupMetadata(
        backup_id="backup_roundtrip",
        timestamp=datetime.now(UTC),
        backup_type=backup_system.BackupType.FULL,
        size_bytes=0,
        checksum="",
        files_included=["payload.txt"],
        databases_backed_up=[],
        retention_tier=backup_system.RetentionTier.DAILY,
        status=backup_system.BackupStatus.COMPLETED,
        location=str(backup_dir),
    )

    archive = await manager._create_archive(backup_dir, metadata)

    assert archive.exists()
    assert not backup_dir.exists()
    assert await manager._verify_backup(archive, metadata.checksum) is True
    listed = await manager.list_backups()
    assert [entry.backup_id for entry in listed] == ["backup_roundtrip"]
