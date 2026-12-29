"""Guard the fleet's MCP tool surface against drift.

Phase 4 of ``docs/plans/2026-11-07-mcp-tool-disambiguation.md`` asks for
a guard that makes the *next* duplicate fail the build instead of
waiting to be found. This module runs that guard's analysis over a
checked-in snapshot of the fleet's ``tools/list`` responses, so CI
catches the defect even when the servers are down.

The snapshot lives at
``tests/fixtures/mcp_surface/tools_list.json`` and is regenerated with:

    python scripts/check_mcp_tool_surface.py --capture \\
        tests/fixtures/mcp_surface/tools_list.json

Regenerate it whenever a server's tool surface changes. A stale
snapshot is itself a defect: it would let a regression through.

The snapshot's ``annotations`` were derived with
``mcp_common.tools.annotations.derive_annotations`` (the same helper the
servers use at registration) because the running fleet still had the
pre-annotation mcp-common loaded when they were added. A live ``--capture``
once the servers restart records the annotations off the served
``tools/list`` instead.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_mcp_tool_surface.py"
FIXTURE_PATH = REPO_ROOT / "tests" / "fixtures" / "mcp_surface" / "tools_list.json"


def _load_guard() -> ModuleType:
    """Import the guard script as a module."""
    spec = importlib.util.spec_from_file_location("check_mcp_tool_surface", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Register before executing: the script's dataclasses resolve their
    # own module through sys.modules, and an unregistered module makes
    # @dataclass fail with a confusing AttributeError.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def guard() -> ModuleType:
    """The guard module under test."""
    return _load_guard()


@pytest.fixture(scope="module")
def surface(guard: ModuleType) -> Any:
    """The analysed fleet surface, built from the checked-in snapshot."""
    assert FIXTURE_PATH.is_file(), (
        f"the MCP surface snapshot is missing: {FIXTURE_PATH}. "
        "Regenerate it with scripts/check_mcp_tool_surface.py --capture."
    )
    return guard.load_fixture(FIXTURE_PATH)


def test_the_snapshot_covers_the_whole_fleet(guard: ModuleType, surface: Any) -> None:
    """The snapshot must hold every server the guard knows about."""
    assert set(surface.tools) == set(guard.SERVER_URLS)
    assert len(surface.served_names) > 400, (
        f"the snapshot only holds {len(surface.served_names)} tool names, "
        "which is too few to be the fleet"
    )


def test_the_capture_writer_matches_the_repo_json_formatter(
    guard: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """GUARD: a capture must write the formatter's JSON, not its own.

    The snapshot is checked in and the repo's JSON formatter rewrites any
    file it disagrees with, so a capture writer with different options
    turns every capture into a whole-file diff. This snapshot carries
    121 non-ASCII characters -- section signs, em dashes, an arrow, a
    Cyrillic 'а' -- and without ``ensure_ascii=False`` they come back
    escaped, and the formatter un-escapes them again.

    The assertion is on the side effect: the characters are written
    literally, and the file is byte-for-byte what the formatter would
    produce. Reverting the writer's options turns this red.
    """
    annotations = {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    }
    probe = guard.Surface()
    probe.tools["mahavishnu"].append(
        guard.ToolRecord(
            name="mahavishnu_probe",
            description="A description with a section sign § and an em dash —.",
            signature="async def mahavishnu_probe()",
            server="mahavishnu",
            annotations=annotations,
        )
    )
    monkeypatch.setattr(guard, "probe_live", lambda urls: probe)

    target = tmp_path / "tools_list.json"
    assert guard.capture({"mahavishnu": "http://localhost:8680/mcp"}, target) == 0

    written = target.read_text(encoding="utf-8")
    assert "§" in written
    assert "—" in written
    assert written == (
        json.dumps(json.loads(written), indent=2, sort_keys=True, ensure_ascii=False)
        + "\n"
    )
    captured = json.loads(written)["servers"]["mahavishnu"]["tools"][0]
    assert captured["annotations"] == annotations, (
        "the capture writer must carry the served annotations into the snapshot"
    )


def test_the_fleet_surface_has_no_violations(guard: ModuleType, surface: Any) -> None:
    """The checked-in fleet surface must be clean.

    This is the check that matters: an empty description makes a tool
    unusable, a duplicate bare name makes the Claude Code picker
    ambiguous, a phantom registry entry sends callers after a tool that
    does not exist, and a drifting parameter signature breaks a caller
    that swaps one server's tool for another's.
    """
    findings = guard.analyse(surface)

    reported = {label: items for label, items in findings.items() if items}
    assert not reported, "MCP tool surface violations:\n" + "\n".join(
        f"  {label}: {items}" for label, items in reported.items()
    )


_VALID_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": True,
}


def test_a_duplicate_tool_name_is_reported(guard: ModuleType, surface: Any) -> None:
    """A duplicated bare name must fail the analysis.

    Proves the guard fires rather than passing vacuously.
    """
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    broken = copy.deepcopy(payload)
    broken["servers"]["akosha"]["tools"].append(
        {
            "name": "mahavishnu_only_tool",
            "description": "A tool that belongs to one server only.",
            "signature": "",
            "annotations": dict(_VALID_ANNOTATIONS),
        }
    )
    broken["servers"]["session-buddy"]["tools"].append(
        {
            "name": "mahavishnu_only_tool",
            "description": "A tool that belongs to one server only.",
            "signature": "",
            "annotations": dict(_VALID_ANNOTATIONS),
        }
    )

    findings = guard.analyse(guard.load_fixture_from_payload(broken))
    assert findings["duplicate tool name"], (
        "a name served by two servers must be reported as a duplicate"
    )


def test_an_empty_description_is_reported(guard: ModuleType, surface: Any) -> None:
    """A tool with no description must fail the analysis."""
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    broken = copy.deepcopy(payload)
    broken["servers"]["akosha"]["tools"].append(
        {
            "name": "akosha_only_tool",
            "description": None,
            "signature": "",
            "annotations": dict(_VALID_ANNOTATIONS),
        }
    )

    findings = guard.analyse(guard.load_fixture_from_payload(broken))
    assert any("akosha_only_tool" in item for item in findings["empty description"]), (
        "a tool with no description must be reported"
    )


def test_an_unannotated_tool_is_reported(guard: ModuleType, surface: Any) -> None:
    """A tool served without annotations must fail the analysis."""
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    broken = copy.deepcopy(payload)
    broken["servers"]["akosha"]["tools"].append(
        {
            "name": "akosha_unannotated_tool",
            "description": "A tool served with no behaviour annotations.",
            "signature": "",
        }
    )

    findings = guard.analyse(guard.load_fixture_from_payload(broken))
    assert any(
        "akosha_unannotated_tool" in item
        for item in findings["missing behaviour annotations"]
    ), "a tool served without annotations must be reported"


def test_a_partial_or_non_boolean_annotation_is_reported(
    guard: ModuleType, surface: Any
) -> None:
    """Every one of the four hints must be present, and must be a boolean."""
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    broken = copy.deepcopy(payload)
    broken["servers"]["akosha"]["tools"].append(
        {
            "name": "akosha_partial_tool",
            "description": "A tool missing openWorldHint.",
            "signature": "",
            "annotations": {
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
            },
        }
    )
    broken["servers"]["oneiric"]["tools"].append(
        {
            "name": "oneiric_non_boolean_tool",
            "description": "A tool whose hint is not a boolean.",
            "signature": "",
            "annotations": {
                "readOnlyHint": "true",
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": True,
            },
        }
    )

    findings = guard.analyse(guard.load_fixture_from_payload(broken))[
        "missing behaviour annotations"
    ]
    partial = next(item for item in findings if "akosha_partial_tool" in item)
    assert "openWorldHint" in partial
    assert any(
        "oneiric_non_boolean_tool" in item and "readOnlyHint" in item
        for item in findings
    )


def test_annotations_are_read_from_the_served_tools_list(
    guard: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The guard judges the wire schema, not Python attributes.

    A tool whose annotations were set on the server object but never
    reached ``tools/list`` is served unannotated: the fake server here
    returns one annotated tool and one whose annotations never made it,
    and only the wire payload is visible to the guard.
    """
    served = [
        {
            "name": "mahavishnu_annotated",
            "description": "An annotated tool.",
            "inputSchema": {"properties": {}, "required": []},
            "annotations": dict(_VALID_ANNOTATIONS),
        },
        {
            "name": "mahavishnu_dropped",
            "description": "An unannotated tool.",
            "inputSchema": {"properties": {}, "required": []},
        },
    ]
    monkeypatch.setattr(guard, "fetch_tools", lambda url: served)

    probe = guard.probe_live({"mahavishnu": "http://localhost:8680/mcp"})
    records = {record.name: record for record in probe.tools["mahavishnu"]}
    assert records["mahavishnu_annotated"].annotations == _VALID_ANNOTATIONS
    assert records["mahavishnu_dropped"].annotations is None
    assert records["mahavishnu_annotated"].missing_annotations == []
    assert records["mahavishnu_dropped"].missing_annotations == list(
        guard.REQUIRED_ANNOTATIONS
    )

    findings = guard.check_annotations(probe)
    assert any("mahavishnu_dropped" in item for item in findings)
    assert not any("mahavishnu_annotated" in item for item in findings)


def test_the_snapshot_annotations_match_the_mcp_common_derivation(
    guard: ModuleType, surface: Any
) -> None:
    """The checked-in snapshot is coherent with the registration helper.

    The snapshot's annotations were derived with mcp-common's helper (the
    live fleet had not restarted with the annotation transform when they
    were added), so they must equal what that helper derives for each
    tool name. Skipped on an mcp-common that predates the annotations
    module.
    """
    annotations_module = pytest.importorskip(
        "mcp_common.tools.annotations",
        reason="mcp-common with tools.annotations is not installed",
    )
    for server, records in surface.tools.items():
        for record in records:
            expected = annotations_module.derive_annotations(record.name).model_dump(
                by_alias=True, exclude_none=True
            )
            assert record.annotations == expected, (
                f"{server}: {record.name} annotations drifted from the "
                "mcp-common derivation"
            )


def test_a_registry_phantom_is_reported(guard: ModuleType, surface: Any) -> None:
    """A registry entry nothing serves must fail the analysis."""
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    broken = copy.deepcopy(payload)
    broken["servers"]["mahavishnu"]["tools"] = [
        tool
        for tool in broken["servers"]["mahavishnu"]["tools"]
        if tool["name"] != "mahavishnu_get_tool_versions"
    ]

    findings = guard.analyse(guard.load_fixture_from_payload(broken))
    assert any(
        "mahavishnu_get_tool_versions" in item
        for item in findings["version registry drift"]
    ), "a registry entry no server serves must be reported as a phantom"


def test_the_shared_baseline_set_is_not_reported_as_a_duplicate(
    guard: ModuleType,
    surface: Any,
) -> None:
    """The shared baseline tools are allowed to appear on several servers.

    ``discover_tools`` and the health trio are served by more than one
    server by design. Flagging them would make the guard noise.
    """
    findings = guard.analyse(surface)
    for item in findings["duplicate tool name"]:
        assert item.split()[0] not in guard.SHARED_BASELINE_TOOLS, (
            f"{item} names a shared baseline tool, which is allowed"
        )


def test_the_channel_tracker_deferral_is_scoped_to_session_buddy(
    guard: ModuleType,
) -> None:
    """The session-buddy deferral does not exempt the name fleet-wide.

    ``track_channel_session`` and ``get_channel_sessions`` are exempt from
    the prefix rule on session-buddy alone and are not in the duplicate
    allowlist. A bare copy re-exposed on another server must fail both
    checks.
    """
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    broken = copy.deepcopy(payload)
    broken["servers"]["mahavishnu"]["tools"].append(
        {
            "name": "track_channel_session",
            "description": "A bare session-buddy tool re-exposed on mahavishnu.",
            "signature": "",
            "annotations": dict(_VALID_ANNOTATIONS),
        }
    )
    probe = guard.load_fixture_from_payload(broken)

    prefix_findings = guard.check_name_prefix(probe)
    assert any(
        "mahavishnu" in item and "track_channel_session" in item
        for item in prefix_findings
    ), "a bare channel-tracker name outside session-buddy must fail the prefix check"
    duplicate_findings = guard.check_duplicates(probe)
    assert any("track_channel_session" in item for item in duplicate_findings), (
        "the channel-tracker pair is not in the duplicate allowlist"
    )
