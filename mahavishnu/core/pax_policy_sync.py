"""Keep the fleet Pax profile's worker policy plugin identical to the repo's.

The ``terminal-pax`` worker enforces its read-only contract through the
``mahavishnu_worker_policy`` drop-in plugin. The profile holds a *copy* of
``scripts/pax/mahavishnu_worker_policy.py``; a stale copy runs a policy that
no longer enforces the worker's Session-Buddy tool surface or fails a denied
tool call, and a missing one runs no policy at all.
Syncing from the repo removes the hand-copy step that lets the two drift.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
from typing import Literal

from pydantic import BaseModel

from mahavishnu.core.errors import ValidationError
from mahavishnu.workers.pax_launch import (
    PAX_DATABASE_ENV,
    PAX_HOME_ENV,
    PAX_POLICY_PLUGIN,
    require_pax_database,
    require_pax_home,
)

REPO_POLICY_SOURCE = (
    Path(__file__).resolve().parents[2] / "scripts" / "pax" / f"{PAX_POLICY_PLUGIN}.py"
)

SyncStatus = Literal["copied", "updated", "up_to_date"]


class PolicySyncResult(BaseModel):
    """What a sync did, so the operator never has to diff the files by hand."""

    status: SyncStatus
    source: Path
    destination: Path


def resolve_plugins_dir() -> Path:
    """The drop-in plugins folder Pax derives from the profile's database.

    Pax loads plugins from ``<database parent>/plugins``, not from the profile
    root, so the destination is derived the same way the worker's launch check
    derives it. ``require_pax_database`` cannot be used here: it also demands
    the plugin already exists, which is the very thing being installed.
    """
    home = Path(require_pax_home())
    raw = os.environ.get(PAX_DATABASE_ENV, "")
    database = Path(raw)
    if not raw or not database.is_absolute() or not database.is_file():
        raise ValidationError(
            f"pax sync-policy requires an existing absolute {PAX_DATABASE_ENV}"
        )
    resolved = database.resolve()
    if home not in resolved.parents:
        raise ValidationError(
            f"pax sync-policy requires {PAX_DATABASE_ENV} ({resolved}) inside "
            f"{PAX_HOME_ENV} ({home})"
        )
    return resolved.parent / "plugins"


def _write_atomically(plugins: Path, destination: Path, content: bytes) -> None:
    """Replace the plugin in one step so a worker never loads a half-written one."""
    plugins.mkdir(exist_ok=True)
    # The temp file lives beside the target so the rename never crosses a device.
    fd, tmp_name = tempfile.mkstemp(dir=plugins, prefix=".policy-sync-")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        tmp.chmod(0o644)
        tmp.replace(destination)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def sync_policy_plugin(source: Path | None = None) -> PolicySyncResult:
    """Copy the repo's policy plugin into the profile's plugins folder.

    Idempotent: identical bytes are left untouched. Fails closed when the
    profile is not configured, the source is missing, or the destination would
    land anywhere but the plugins folder; after a write it re-runs the worker's
    own launch check so a successful sync means the worker will accept it.
    """
    source = REPO_POLICY_SOURCE if source is None else source
    if not source.is_file():
        raise ValidationError(f"policy plugin source not found: {source}")
    plugins = resolve_plugins_dir()
    destination = plugins / f"{PAX_POLICY_PLUGIN}.py"
    if destination.is_symlink() or destination.resolve().parent != plugins.resolve():
        raise ValidationError(
            f"refusing to write {destination}: it must be a regular file "
            f"directly inside {plugins}"
        )

    content = source.read_bytes()
    if not destination.exists():
        status: SyncStatus = "copied"
    elif destination.read_bytes() == content:
        return PolicySyncResult(
            status="up_to_date", source=source, destination=destination
        )
    else:
        status = "updated"

    _write_atomically(plugins, destination, content)
    require_pax_database()
    return PolicySyncResult(status=status, source=source, destination=destination)
