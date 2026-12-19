#!/usr/bin/env python3
"""Publish Mahavishnu's tracked home-scoped operator assets to ``~``.

The fleet configuration under ``.pax/home-assets/`` is the source of truth for
the operator assets that must exist across every repository: global
instructions, agents, skills, and machine-wide Pax hooks and plugins. The
manifest (``.pax/home-assets/manifest.json``) maps each tracked source to its
home destination so the home scope can be reproduced from git rather than
hand-maintained.

Safety rules baked into this script, matching ``publish_agents.py``:

* **Copies, never symlinks.** Symlinks in the source or target are skipped and
  reported. Both sides are read with ``O_NOFOLLOW`` and checked to be regular
  files before use.
* **Nothing is ever deleted.** A target file the manifest does not own is left
  alone and reported. There is no prune, no cleanup, no force-delete.
* **Only home destinations.** Targets must be written with a leading ``~/``;
  sources must live inside the manifest's directory.
* **No commits, no pushes.** Publishing writes files atomically and leaves
  review and commit to the operator.
"""

from __future__ import annotations

import argparse
import errno
import fnmatch
import json
import logging
import os
import stat
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

try:
    from scripts.publish_agents import is_within, read_regular_file
except ModuleNotFoundError:  # pragma: no cover - direct script execution
    from publish_agents import (  # ty: ignore[import-not-found]
        is_within,
        read_regular_file,
    )

logger = logging.getLogger(__name__)

type State = Literal["identical", "drift", "missing"]
type AssetKind = Literal["file", "tree"]

MODE_CHECK = "check"
MODE_DRY_RUN = "dry-run"
MODE_PUBLISH = "publish"


@dataclass(frozen=True)
class AssetSpec:
    """One manifest entry: a tracked source mapped to a home destination."""

    name: str
    kind: AssetKind
    source_rel: str
    target_rel: str
    source: Path
    target: Path
    exclude: tuple[str, ...]


@dataclass(frozen=True)
class FilePlan:
    """One tracked file and what the home destination currently holds for it."""

    asset: str
    name: str
    source: Path | None
    target: Path
    state: State


@dataclass(frozen=True)
class SkippedFile:
    """A file the scan refused to read, and why."""

    asset: str
    name: str
    reason: str


@dataclass(frozen=True)
class HomePlan:
    """The full comparison between the tracked home assets and home."""

    manifest_path: Path
    source_root: Path
    assets: tuple[AssetSpec, ...]
    files: tuple[FilePlan, ...]
    target_only: tuple[str, ...]
    skipped_source: tuple[SkippedFile, ...]
    skipped_target: tuple[SkippedFile, ...]


class ManifestError(ValueError):
    """The home-asset manifest is missing or malformed."""


def default_manifest_path() -> Path:
    """Return the repository's home-asset manifest."""
    return (
        Path(__file__).resolve().parent.parent
        / ".pax"
        / "home-assets"
        / "manifest.json"
    )


def _excluded(relative: str, patterns: tuple[str, ...]) -> bool:
    """Return True when *relative* matches any manifest exclude pattern."""
    name = relative.rsplit("/", 1)[-1]
    for pattern in patterns:
        if pattern.endswith("/**"):
            prefix = pattern[:-3]
            if relative == prefix or relative.startswith(prefix + "/"):
                return True
        if fnmatch.fnmatchcase(relative, pattern):
            return True
        if "/" not in pattern and fnmatch.fnmatchcase(name, pattern):
            return True
    return False


def _validate_source_field(value: object, manifest_dir: Path) -> str:
    if not isinstance(value, str) or not value:
        raise ManifestError("asset source must be a non-empty string")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise ManifestError(f"asset source must stay inside the manifest root: {value}")
    resolved = (manifest_dir / path).resolve()
    if not is_within(manifest_dir.resolve(), resolved):
        raise ManifestError(f"asset source escapes the manifest root: {value}")
    return path.as_posix().rstrip("/")


def _validate_target_field(value: object) -> str:
    if not isinstance(value, str) or not value.startswith("~/"):
        raise ManifestError(f"asset target must start with '~/': {value!r}")
    parts = Path(value).parts
    if ".." in parts:
        raise ManifestError(f"asset target must not contain '..': {value}")
    return value


def _read_exclude(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ManifestError("asset exclude must be a list of strings")
    return tuple(value)


def load_manifest(manifest_path: Path) -> tuple[Path, tuple[AssetSpec, ...]]:
    """Read and validate *manifest_path*, returning its root and asset specs."""
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ManifestError(f"cannot read manifest {manifest_path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ManifestError(
            f"manifest {manifest_path} is not valid JSON: {exc}"
        ) from exc
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise ManifestError("manifest must be an object with version 1")
    raw_assets = payload.get("assets")
    if not isinstance(raw_assets, list) or not raw_assets:
        raise ManifestError("manifest must declare a non-empty assets list")

    source_root = manifest_path.parent.resolve()
    specs: list[AssetSpec] = []
    seen_names: set[str] = set()
    for raw in raw_assets:
        if not isinstance(raw, dict):
            raise ManifestError("each asset must be an object")
        name = raw.get("name")
        if not isinstance(name, str) or not name:
            raise ManifestError("asset name must be a non-empty string")
        if name in seen_names:
            raise ManifestError(f"duplicate asset name: {name}")
        seen_names.add(name)
        kind = raw.get("kind")
        if kind not in ("file", "tree"):
            raise ManifestError(f"asset {name}: kind must be 'file' or 'tree'")
        source_rel = _validate_source_field(raw.get("source"), source_root)
        target_rel = _validate_target_field(raw.get("target"))
        exclude = _read_exclude(raw.get("exclude"))
        specs.append(
            AssetSpec(
                name=name,
                kind=kind,
                source_rel=source_rel,
                target_rel=target_rel,
                source=source_root / source_rel,
                target=Path(target_rel).expanduser(),
                exclude=exclude,
            )
        )
    return source_root, tuple(specs)


def _scan_tree(root: Path) -> tuple[list[tuple[str, Path]], list[tuple[str, str]]]:
    """Return regular files and skipped paths under *root*, without symlinks."""
    if not root.is_dir() or root.is_symlink():
        return [], []
    files: list[tuple[str, Path]] = []
    skipped: list[tuple[str, str]] = []
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(directory)
        kept_dirs: list[str] = []
        for dirname in sorted(dirnames):
            path = base / dirname
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                skipped.append((rel, "symlink — not read"))
            else:
                kept_dirs.append(dirname)
        dirnames[:] = kept_dirs
        for filename in sorted(filenames):
            path = base / filename
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                skipped.append((rel, "symlink — not read"))
            else:
                files.append((rel, path))
    return files, skipped


def _source_entries(
    spec: AssetSpec,
) -> tuple[list[tuple[str, Path]], list[SkippedFile]]:
    skipped: list[SkippedFile] = []
    if spec.kind == "file":
        rel = spec.source_rel.rsplit("/", 1)[-1]
        if not spec.source.exists():
            skipped.append(SkippedFile(spec.name, spec.source_rel, "source missing"))
            return [], skipped
        if not spec.source.is_file() or spec.source.is_symlink():
            skipped.append(
                SkippedFile(spec.name, spec.source_rel, "source is not a regular file")
            )
            return [], skipped
        return [(rel, spec.source)], skipped
    if not spec.source.is_dir() or spec.source.is_symlink():
        skipped.append(
            SkippedFile(spec.name, spec.source_rel, "source directory not found")
        )
        return [], skipped
    files, skipped_raw = _scan_tree(spec.source)
    kept: list[tuple[str, Path]] = []
    for rel, path in files:
        if _excluded(rel, spec.exclude):
            continue
        if not is_within(spec.source.resolve(), path.resolve(strict=False)):
            skipped.append(
                SkippedFile(spec.name, rel, "resolves outside the source tree")
            )
            continue
        kept.append((rel, path))
    for rel, reason in skipped_raw:
        if not _excluded(rel, spec.exclude):
            skipped.append(SkippedFile(spec.name, rel, reason))
    return kept, skipped


def build_plan(manifest_path: Path) -> HomePlan:
    """Compare the tracked home assets with the user's home directory."""
    source_root, specs = load_manifest(manifest_path)
    plans: list[FilePlan] = []
    target_only: list[str] = []
    skipped_source: list[SkippedFile] = []
    skipped_target: list[SkippedFile] = []

    for spec in specs:
        entries, source_skips = _source_entries(spec)
        skipped_source.extend(source_skips)
        source_names = {rel for rel, _ in entries}

        target_files: dict[str, Path] = {}
        if spec.kind == "tree":
            found, target_skips = _scan_tree(spec.target)
            for rel, path in found:
                if not _excluded(rel, spec.exclude):
                    target_files[rel] = path
            for rel, reason in target_skips:
                if not _excluded(rel, spec.exclude):
                    skipped_target.append(SkippedFile(spec.name, rel, reason))
            for rel in sorted(set(target_files) - source_names):
                target_only.append(f"{spec.name}: {rel}")
        else:
            target = spec.target
            if target.is_symlink():
                skipped_target.append(
                    SkippedFile(spec.name, spec.target_rel, "symlink — not read")
                )
            elif target.exists() and stat.S_ISREG(target.stat().st_mode):
                target_files[spec.source_rel.rsplit("/", 1)[-1]] = target

        for rel, source_path in entries:
            if spec.kind == "file":
                target_path = spec.target
                name = spec.source_rel
            else:
                target_path = spec.target / rel
                name = f"{spec.name}: {rel}"
            existing = target_files.get(rel)
            if existing is None:
                state: State = "missing"
            else:
                try:
                    source_bytes = read_regular_file(source_path)
                    target_bytes = read_regular_file(existing)
                except OSError as exc:
                    skipped_target.append(
                        SkippedFile(
                            spec.name,
                            rel or spec.target_rel,
                            f"not readable — {exc.strerror or exc}",
                        )
                    )
                    state = "missing"
                else:
                    state = "identical" if target_bytes == source_bytes else "drift"
            plans.append(
                FilePlan(
                    asset=spec.name,
                    name=name,
                    source=source_path,
                    target=target_path,
                    state=state,
                )
            )

    return HomePlan(
        manifest_path=manifest_path.resolve(),
        source_root=source_root,
        assets=specs,
        files=tuple(plans),
        target_only=tuple(target_only),
        skipped_source=tuple(skipped_source),
        skipped_target=tuple(skipped_target),
    )


def _copy_atomically(source: Path, target: Path) -> None:
    """Copy *source* to *target* atomically, preserving its permission bits.

    ``mkstemp`` plus ``os.replace`` replaces a symlink planted at the target
    instead of following it. The source is opened with ``O_NOFOLLOW`` and
    checked to be a regular file before its bytes are read.
    """
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, "not a regular file", str(source))
        with os.fdopen(fd, "rb", closefd=False) as stream:
            payload = stream.read()
    finally:
        os.close(fd)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(payload)
        os.chmod(tmp_path, stat.S_IMODE(info.st_mode))
        os.replace(tmp_path, target)
    except OSError:
        tmp_path.unlink(missing_ok=True)
        raise


def _add_names(lines: list[str], names: list[str]) -> None:
    if not names:
        lines.append("  (none)")
        return
    for name in names:
        lines.append(f"  - {name}")


def render_report(
    plan: HomePlan,
    mode: str,
    to_write: tuple[str, ...],
    written: tuple[str, ...],
) -> str:
    """Render the human-readable home-asset publish report."""
    lines: list[str] = []
    identical = [f.name for f in plan.files if f.state == "identical"]
    drift = [f.name for f in plan.files if f.state == "drift"]
    missing = [f.name for f in plan.files if f.state == "missing"]

    lines.append("=== HOME ASSET PUBLISH REPORT ===")
    lines.append(f"manifest : {plan.manifest_path}")
    lines.append(f"source   : {plan.source_root}")
    lines.append(f"mode     : {mode}")
    lines.append("")
    lines.append("counts:")
    lines.append(f"  assets:             {len(plan.assets):>3}")
    lines.append(f"  files:              {len(plan.files):>3}")
    lines.append(f"    identical:        {len(identical):>3}")
    lines.append(f"    drift:            {len(drift):>3}")
    lines.append(f"    missing:          {len(missing):>3}")
    lines.append(f"  target-only:        {len(plan.target_only):>3}")
    lines.append(f"  unreadable source:  {len(plan.skipped_source):>3}")
    lines.append(f"  unreadable target:  {len(plan.skipped_target):>3}")
    lines.append("")

    lines.append("drift (the target differs from the tracked home assets):")
    _add_names(lines, drift)
    lines.append("")
    lines.append("missing at the target:")
    _add_names(lines, missing)
    lines.append("")
    lines.append("target-only (not owned by the manifest — left alone, never deleted):")
    _add_names(lines, list(plan.target_only))
    lines.append("")
    lines.append("unreadable source files (symlink or outside the source tree):")
    if plan.skipped_source:
        for entry in plan.skipped_source:
            lines.append(f"  - {entry.asset}: {entry.name}")
            lines.append(f"      {entry.reason}")
        lines.append("  These were not read and not published.")
    else:
        lines.append("  (none)")
    lines.append("")
    lines.append("unreadable target files (symlink or outside the target tree):")
    if plan.skipped_target:
        for entry in plan.skipped_target:
            lines.append(f"  - {entry.asset}: {entry.name}")
            lines.append(f"      {entry.reason}")
        lines.append("  These were not read and not compared; nothing was deleted.")
    else:
        lines.append("  (none)")
    lines.append("")

    if mode == MODE_PUBLISH:
        lines.append(f"wrote {len(written)} file(s):")
        _add_names(lines, list(written))
    elif mode == MODE_DRY_RUN:
        lines.append(f"would write {len(to_write)} file(s) (nothing was written):")
        _add_names(lines, list(to_write))
    lines.append("")
    lines.append(
        "nothing at the target is deleted by this script (no prune, no cleanup)."
    )
    if mode == MODE_CHECK:
        lines.append("")
        if drift or missing or plan.skipped_source or plan.skipped_target:
            lines.append("RESULT: drift detected against the home assets.")
        else:
            lines.append("RESULT: the home assets match the manifest.")
    elif mode == MODE_DRY_RUN:
        lines.append("")
        lines.append(f"RESULT: nothing written; {len(to_write)} file(s) would change.")
    else:
        lines.append("")
        lines.append(
            f"RESULT: published {len(written)} file(s); "
            f"{len(plan.skipped_source)} source file(s) unreadable."
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""
    parser = argparse.ArgumentParser(
        prog="publish_home_assets.py",
        description=(
            "Publish Mahavishnu's tracked home-scoped operator assets to the "
            "user's home. The tracked manifest is the source of truth."
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Report drift against home. Writes nothing. This is the default.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show exactly what --publish would write, and write nothing.",
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="Copy the tracked home assets to their home destinations.",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Manifest path (default: <repo>/.pax/home-assets/manifest.json).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the home-asset check (or publish) and return the exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.check and (args.publish or args.dry_run):
        parser.error("--check cannot be combined with --publish or --dry-run")
    if args.dry_run:
        mode = MODE_DRY_RUN
    elif args.publish:
        mode = MODE_PUBLISH
    else:
        mode = MODE_CHECK

    manifest_path = (args.manifest or default_manifest_path()).expanduser().resolve()
    if not manifest_path.is_file():
        print(f"error: manifest not found: {manifest_path}", file=sys.stderr)
        return 2
    try:
        plan = build_plan(manifest_path)
    except ManifestError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    to_write = tuple(f.name for f in plan.files if f.state != "identical")
    written: list[str] = []
    if mode == MODE_PUBLISH:
        for item in plan.files:
            if item.state == "identical" or item.source is None:
                continue
            try:
                _copy_atomically(item.source, item.target)
            except OSError:
                print(f"error: failed to write {item.target}", file=sys.stderr)
                return 2
            written.append(item.name)

    print(render_report(plan, mode, to_write, tuple(written)))

    if mode == MODE_CHECK:
        drifted = any(f.state != "identical" for f in plan.files)
        return 1 if drifted or plan.skipped_source or plan.skipped_target else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
