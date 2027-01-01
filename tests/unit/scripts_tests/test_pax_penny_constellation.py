"""Tests for the Pax Constellation layout in Penny's plugin and launcher.

Covers the pure formatting helpers, the session-local snapshot and its
generation guards, the bounded client readers' result normalization, the
refresh lifecycle, footer-segment gating, ``/fleet`` and ``/activity``
rendering, and the ``/tasks`` token layout in the launcher.

The plugin and launcher are loaded from the tracked home assets with
``importlib`` and minimal ``pydantic_ai_pax`` stubs — this is the documented
repo-venv test lane (the Pax interpreter has no pytest).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
import importlib.util
import io
import json
from pathlib import Path
import re
import sys
import types
from typing import Any, Self

import pytest
from rich.cells import cell_len as rich_cell_len
from rich.table import Table

pytestmark = pytest.mark.unit

_PAX_DIR = Path(__file__).resolve().parents[3] / ".pax" / "home-assets" / "pax"
_PENNY = _PAX_DIR / "plugins" / "penny.py"
_LAUNCHER = _PAX_DIR / "penny-pax-launch.py"

FLEET_ORDER = (
    "mahavishnu",
    "session-buddy",
    "akosha",
    "crackerjack",
    "oneiric",
    "bodai-kit",
)
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _load_module(path: Path, name: str) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _install_stubs(monkeypatch: pytest.MonkeyPatch) -> None:
    class Placeholder:
        def __init__(self, **kwargs: object) -> None:
            self.__dict__.update(kwargs)

    class Plugin:
        def __init__(self, host: object = None, settings: object = None) -> None:
            self.host = host
            self.settings = settings

    commands = types.ModuleType("pydantic_ai_pax.commands")
    commands.Command = Placeholder  # ty: ignore[missing-attribute]
    plugins = types.ModuleType("pydantic_ai_pax.plugins")
    plugins.Plugin = Plugin  # ty: ignore[missing-attribute]
    plugins.ConversationChanged = Placeholder  # ty: ignore[missing-attribute]
    plugins.SessionStart = Placeholder  # ty: ignore[missing-attribute]
    messages = types.ModuleType("pydantic_ai.messages")
    messages.ToolReturnPart = Placeholder  # ty: ignore[missing-attribute]
    pydantic_ai = types.ModuleType("pydantic_ai")
    pydantic_ai.messages = messages  # ty: ignore[missing-attribute]
    pax = types.ModuleType("pydantic_ai_pax")
    pax.commands = commands  # ty: ignore[missing-attribute]
    pax.plugins = plugins  # ty: ignore[missing-attribute]
    for name, module in {
        "pydantic_ai": pydantic_ai,
        "pydantic_ai.messages": messages,
        "pydantic_ai_pax": pax,
        "pydantic_ai_pax.commands": commands,
        "pydantic_ai_pax.plugins": plugins,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)


def _load_penny(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    _install_stubs(monkeypatch)
    return _load_module(_PENNY, "pax_penny_constellation_test")


class _Console:
    """A minimal Rich-console double: records prints, reports terminal-ness."""

    def __init__(self, *, terminal: bool) -> None:
        self.is_terminal = terminal
        self.printed: list[object] = []

    def print(self, *args: object) -> None:
        self.printed.append(args[0] if len(args) == 1 else args)


class _Stdin:
    def __init__(self, *, tty: bool) -> None:
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


def _host(
    *, terminal: bool = True, directory: Path | None = None
) -> types.SimpleNamespace:
    warned: list[str] = []

    def warn(message: str) -> None:
        warned.append(message)

    return types.SimpleNamespace(
        console=_Console(terminal=terminal),
        directory=directory or Path("/tmp/not-a-core-checkout"),
        warn=warn,
        _warned=warned,
    )


def _interactive_env(
    monkeypatch: pytest.MonkeyPatch, penny: types.ModuleType, *, tty: bool = True
) -> None:
    monkeypatch.setenv("PENNY_LAUNCH", "1")
    monkeypatch.setattr(penny.sys, "stdin", _Stdin(tty=tty))


_PENNY_ANSI = (
    "#36182D",
    "#FF2424",
    "#2CF54A",
    "#D9C152",
    "#22D3EE",
    "#A06BFF",
    "#9B77FF",
    "#C9D6E2",
    "#9A9086",
    "#FF5555",
    "#49353F",
    "#FFB347",
    "#6B93FF",
    "#FF9E2E",
    "#3B66FF",
    "#F0E0FD",
)


def _install_colors_theme(
    monkeypatch: pytest.MonkeyPatch,
    *,
    name: str = "penny",
    ansi: tuple[str, ...] = _PENNY_ANSI,
) -> tuple[types.SimpleNamespace, list[tuple[str, object]]]:
    palette = types.SimpleNamespace(
        name=name, bg="#000000", fg="#BBBBBB", ansi=tuple(ansi)
    )
    applied: list[tuple[str, object]] = []

    def apply(theme_name: str, *, output: object) -> None:
        applied.append((theme_name, output))

    theme = types.ModuleType("pydantic_ai_pax.ui.rendering.theme")
    theme.name = lambda: name  # ty: ignore[missing-attribute]
    theme.current = lambda: palette  # ty: ignore[missing-attribute]
    theme.apply = apply  # ty: ignore[missing-attribute]
    rendering = types.ModuleType("pydantic_ai_pax.ui.rendering")
    rendering.theme = theme  # ty: ignore[missing-attribute]
    ui = types.ModuleType("pydantic_ai_pax.ui")
    ui.rendering = rendering  # ty: ignore[missing-attribute]
    pax = sys.modules.get("pydantic_ai_pax") or types.ModuleType("pydantic_ai_pax")
    pax.ui = ui  # ty: ignore[missing-attribute]
    for module_name, module in {
        "pydantic_ai_pax": pax,
        "pydantic_ai_pax.ui": ui,
        "pydantic_ai_pax.ui.rendering": rendering,
        "pydantic_ai_pax.ui.rendering.theme": theme,
    }.items():
        monkeypatch.setitem(sys.modules, module_name, module)
    return palette, applied


def _services_all_ok() -> dict[str, tuple[str, bool]]:
    return dict.fromkeys(FLEET_ORDER, ("ok", True))


def _fleet_read(
    penny: types.ModuleType,
    services: dict[str, tuple[str, bool]],
    configured: tuple[str, ...] | list[str] = FLEET_ORDER,
    *,
    errors: list[object] | None = None,
    complete: bool | None = None,
) -> Any:
    if complete is None:
        complete = (
            not errors
            and bool(configured)
            and all(name in services for name in configured)
        )
    return penny._FleetRead(
        services=dict(services),
        configured_services=tuple(configured),
        errors=list(errors or []),
        complete=complete,
    )


def _seeded_fleet_snapshot(
    penny: types.ModuleType,
    services: dict[str, tuple[str, bool]] | None = None,
    configured: tuple[str, ...] | list[str] = FLEET_ORDER,
    *,
    now: float = 1000.0,
    errors: list[object] | None = None,
    complete: bool | None = None,
) -> Any:
    snapshot = penny._Snapshot()
    read = _fleet_read(
        penny,
        _services_all_ok() if services is None else services,
        configured,
        errors=errors,
        complete=complete,
    )
    generation = snapshot.begin_fleet(now - 1.0)
    snapshot.apply_fleet(generation, read, now)
    return snapshot


def _event(
    *,
    source: str = "crackerjack",
    topic: str = "workflow.completed",
    timestamp: str = "2026-12-20T07:42:00+00:00",
    message_id: str = "1766216520000-0",
    payload: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "message_id": message_id,
        "topic": topic,
        "timestamp": timestamp,
        "source": source,
        "payload": dict(payload or {}),
    }


def _activity_read(
    penny: types.ModuleType,
    events: list[dict[str, object]],
    *,
    bus_reachable: bool = True,
    scanned: int | None = None,
    truncated: bool = False,
) -> Any:
    return penny._ActivityRead(
        sources=[{"source": "all", "events": list(events)}],
        events=list(events),
        bus_reachable=bus_reachable,
        scanned=len(events) if scanned is None else scanned,
        truncated=truncated,
    )


def _seeded_activity_snapshot(
    penny: types.ModuleType,
    events: list[dict[str, object]],
    *,
    now: float = 1000.0,
    bus_reachable: bool = True,
    scanned: int | None = None,
    truncated: bool = False,
) -> Any:
    snapshot = penny._Snapshot()
    read = _activity_read(
        penny,
        events,
        bus_reachable=bus_reachable,
        scanned=scanned,
        truncated=truncated,
    )
    event = penny.newest_usable_event(read.events) if bus_reachable else None
    generation = snapshot.begin_activity(now - 1.0)
    snapshot.apply_activity(generation, read, event, now)
    return snapshot


# ---------------------------------------------------------------------------
# Fleet status mapping and the fleet fragment
# ---------------------------------------------------------------------------


def test_status_mapping_aliases_and_reachability_precedence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    display = penny._display_status

    assert display("ok", True) == "ok"
    assert display("healthy", True) == "ok"
    assert display("degraded", True) == "warn"
    assert display("warming_up", True) == "warn"
    assert display("unhealthy", True) == "fail"
    assert display("failed", True) == "fail"
    assert display("unknown", True) == "unk"
    assert display("nonsense", True) == "unk"
    assert display("disabled", True) == "off"
    assert display("disabled", False) == "off"
    assert display("ok", False) == "down"
    assert display("degraded", False) == "down"


def test_fleet_fragment_all_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    penny = _load_penny(monkeypatch)
    snapshot = _seeded_fleet_snapshot(penny, now=100.0)

    assert penny.fleet_fragment(snapshot, now=100.0) == "fleet 6/6"


def test_fleet_fragment_names_one_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    services = _services_all_ok()
    services["oneiric"] = ("warming_up", True)
    snapshot = _seeded_fleet_snapshot(penny, services, now=100.0)

    assert penny.fleet_fragment(snapshot, now=100.0) == "fleet 5/6 !Oneiric"


def test_fleet_fragment_alias_entries_count_and_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    services = dict.fromkeys(FLEET_ORDER, ("healthy", True))
    services["oneiric"] = ("failed", True)
    snapshot = _seeded_fleet_snapshot(penny, services, now=100.0)

    assert penny.fleet_fragment(snapshot, now=100.0) == "fleet 5/6 !Oneiric"


def test_fleet_fragment_multiple_failures_use_plus_n(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    services = _services_all_ok()
    services["oneiric"] = ("degraded", True)
    services["crackerjack"] = ("unhealthy", True)
    services["akosha"] = ("unknown", False)
    snapshot = _seeded_fleet_snapshot(penny, services, now=100.0)

    assert penny.fleet_fragment(snapshot, now=100.0) == "fleet 3/6 !Akosha+2"


def test_fleet_fragment_disabled_only_reports_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    services = _services_all_ok()
    services["oneiric"] = ("disabled", False)
    snapshot = _seeded_fleet_snapshot(penny, services, now=100.0)

    assert penny.fleet_fragment(snapshot, now=100.0) == "fleet 5/6 off"


def test_fleet_fragment_disabled_is_not_named_as_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    services = _services_all_ok()
    services["oneiric"] = ("disabled", False)
    services["crackerjack"] = ("degraded", True)
    snapshot = _seeded_fleet_snapshot(penny, services, now=100.0)

    assert penny.fleet_fragment(snapshot, now=100.0) == "fleet 4/6 !Crackerjack"


def test_fleet_fragment_unknown_when_no_cache_or_partial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    assert penny.fleet_fragment(penny._Snapshot(), now=100.0) == "fleet ?"

    services = _services_all_ok()
    del services["oneiric"]
    partial = _seeded_fleet_snapshot(
        penny, services, errors=[{"section": "services"}], complete=False, now=100.0
    )
    assert penny.fleet_fragment(partial, now=100.0) == "fleet ?"

    missing_entry = _seeded_fleet_snapshot(penny, services, complete=True, now=100.0)
    assert penny.fleet_fragment(missing_entry, now=100.0) == "fleet ?"


def test_fleet_fragment_unknown_when_stale_or_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    snapshot = _seeded_fleet_snapshot(penny, now=100.0)
    assert penny.fleet_fragment(snapshot, now=190.0) == "fleet 6/6"
    assert penny.fleet_fragment(snapshot, now=190.001) == "fleet ?"

    snapshot.fail_fleet(snapshot.fleet_generation, "fleet: RuntimeError: x", 100.0)
    assert penny.fleet_fragment(snapshot, now=101.0) == "fleet ?"


def test_fleet_fragment_truncates_at_22_cells_preserving_plus_n(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    long_names = ("first-really-long-service", "second-really-long-service")
    services = dict.fromkeys(long_names, ("degraded", True))
    snapshot = _seeded_fleet_snapshot(penny, services, configured=long_names, now=100.0)

    fragment = penny.fleet_fragment(snapshot, now=100.0)
    assert penny.cell_len(fragment) <= 22
    assert fragment.startswith("fleet 0/2 !")
    assert fragment.endswith("+1")
    assert "…" in fragment

    single = _seeded_fleet_snapshot(
        penny,
        services={long_names[0]: ("degraded", True)},
        configured=(long_names[0],),
        now=100.0,
    )
    single_fragment = penny.fleet_fragment(single, now=100.0)
    assert penny.cell_len(single_fragment) <= 22
    assert single_fragment.startswith("fleet 0/1 !")
    assert single_fragment.endswith("…")


# ---------------------------------------------------------------------------
# Fleet read parsing and /fleet rows
# ---------------------------------------------------------------------------


def test_parse_fleet_read_canonical_order_and_completeness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    data = {
        "services": {name: {"status": "ok", "reachable": True} for name in FLEET_ORDER},
        "configured_services": list(FLEET_ORDER),
        "errors": [],
    }
    read = penny.parse_fleet_read(data)

    assert list(read.services) == list(FLEET_ORDER)
    assert read.configured_services == FLEET_ORDER
    assert read.complete is True


def test_parse_fleet_read_preserves_non_default_config_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    configured = ["zeta", "alpha", "mid"]
    data = {
        "services": {
            name: {"status": "healthy", "reachable": True} for name in configured
        },
        "configured_services": configured,
        "errors": [],
    }
    read = penny.parse_fleet_read(data)

    assert read.configured_services == tuple(configured)
    assert read.complete is True
    rows = penny.fleet_rows(read)
    assert [label for label, _ in rows] == ["zeta", "alpha", "mid"]


def test_parse_fleet_read_absent_configured_services_is_incomplete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    data = {
        "services": {
            "mahavishnu": {"status": "ok", "reachable": True},
            "akosha": {"status": "ok", "reachable": True},
        },
        "errors": [],
    }
    read = penny.parse_fleet_read(data)

    assert read.configured_services == ("mahavishnu", "akosha")
    assert read.complete is False


def test_parse_fleet_read_incomplete_on_errors_missing_or_invalid_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    base = {name: {"status": "ok", "reachable": True} for name in FLEET_ORDER}

    with_errors = penny.parse_fleet_read(
        {
            "services": base,
            "configured_services": list(FLEET_ORDER),
            "errors": [{"section": "services", "message": "cut off"}],
        }
    )
    assert with_errors.complete is False
    assert with_errors.errors

    missing = dict(base)
    del missing["akosha"]
    missing_read = penny.parse_fleet_read(
        {
            "services": missing,
            "configured_services": list(FLEET_ORDER),
            "errors": [],
        }
    )
    assert missing_read.complete is False

    bad_status = dict(base)
    bad_status["oneiric"] = {"status": "weird", "reachable": True}
    bad_status_read = penny.parse_fleet_read(
        {
            "services": bad_status,
            "configured_services": list(FLEET_ORDER),
            "errors": [],
        }
    )
    assert bad_status_read.complete is False
    assert bad_status_read.services["oneiric"] == ("unknown", False)
    assert penny._display_status(*bad_status_read.services["oneiric"]) == "down"

    bad_reachable = dict(base)
    bad_reachable["oneiric"] = {"status": "ok"}
    bad_reachable_read = penny.parse_fleet_read(
        {
            "services": bad_reachable,
            "configured_services": list(FLEET_ORDER),
            "errors": [],
        }
    )
    assert bad_reachable_read.complete is False
    assert bad_reachable_read.services["oneiric"] == ("unknown", False)


def test_parse_fleet_read_rejects_wrong_typed_sections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    with pytest.raises(penny._ReadError):
        penny.parse_fleet_read({"configured_services": []})
    with pytest.raises(penny._ReadError):
        penny.parse_fleet_read({"services": [], "errors": []})
    with pytest.raises(penny._ReadError):
        penny.parse_fleet_read({"services": {}, "errors": "none"})


def test_fleet_rows_order_missing_extra_and_bodai_kit_last(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    configured = ["mahavishnu", "bodai-kit", "akosha", "oneiric", "session-buddy"]
    services = {
        "mahavishnu": ("ok", True),
        "akosha": ("warming_up", True),
        "oneiric": ("disabled", False),
        "bodai-kit": ("ok", True),
        "extra-tool": ("ok", True),
        # session-buddy is configured but missing from the map
    }
    read = _fleet_read(penny, services, configured, complete=False)
    rows = penny.fleet_rows(read)

    assert [label for label, _ in rows] == [
        "Mahavishnu",
        "Akosha",
        "Oneiric",
        "Session-Buddy",
        "extra-tool",
        "Bodai-Kit",
    ]
    # Missing configured service becomes unk (never ok); Bodai-Kit appears once, last.
    assert rows[3] == ("Session-Buddy", "unk")
    assert [label for label, _ in rows].count("Bodai-Kit") == 1


def test_fleet_rows_put_bodai_kit_last_and_extra_before_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    configured = ["mahavishnu", "akosha", "bodai-kit"]
    services = {
        "mahavishnu": ("ok", True),
        "akosha": ("ok", True),
        "bodai-kit": ("ok", True),
        "zz-extra": ("degraded", True),
    }
    rows = penny.fleet_rows(_fleet_read(penny, services, configured))

    assert [label for label, _ in rows] == [
        "Mahavishnu",
        "Akosha",
        "zz-extra",
        "Bodai-Kit",
    ]
    assert rows[-1] == ("Bodai-Kit", "ok")
    assert ("zz-extra", "warn") in rows


def test_fleet_rows_never_prints_ok_for_unreadable_services(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    services = _services_all_ok()
    services["akosha"] = ("ok", False)
    services["oneiric"] = ("unknown", False)
    read = _fleet_read(penny, services, FLEET_ORDER)
    rows = penny.fleet_rows(read)
    lookup = dict(rows)

    assert lookup["Akosha"] == "down"
    assert lookup["Oneiric"] == "down"
    assert lookup["Mahavishnu"] == "ok"


# ---------------------------------------------------------------------------
# Activity event time, selection, last fragment, and rows
# ---------------------------------------------------------------------------


def test_event_time_prefers_producer_then_stream_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)

    authored = penny.event_time(
        _event(timestamp="2026-12-20T09:42:00+02:00", message_id="1-0")
    )
    assert authored == datetime(2026, 12, 20, 7, 42, tzinfo=UTC)

    estimated = penny.event_time(
        _event(timestamp="unknown", message_id="1700000000000-0")
    )
    assert estimated == datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC)

    assert penny.event_time(_event(timestamp="unknown", message_id="bad-id")) is None


def test_event_time_rejects_naive_and_unusable_timestamps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    # A naive authored time is rejected, so the stream-id estimate is used.
    naive = penny.event_time(
        _event(timestamp="2026-12-20T07:42:00", message_id="1700000000000-0")
    )
    assert naive == datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC)
    assert penny.event_time(_event(timestamp="yesterday", message_id="x")) is None
    assert penny.event_time(_event(timestamp=None, message_id="bad")) is None  # type: ignore[arg-type]


def test_newest_usable_event_mixed_naive_aware_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    events = [
        _event(
            source="akosha",
            topic="aggregation.finished",
            timestamp="2026-12-20T08:00:00+02:00",  # 06:00Z
            message_id="10-0",
        ),
        _event(
            source="mahavishnu",
            topic="workflow.completed",
            timestamp="2026-12-20T07:00:00Z",
            message_id="11-0",
        ),
        _event(
            source="crackerjack",
            topic="naive.event",
            timestamp="2026-12-20T09:00:00",  # naive: unusable
            message_id="12-0",
        ),
        _event(
            source="crackerjack",
            topic="unknown.event",
            timestamp="unknown",
            message_id="bad",
        ),
    ]
    newest = penny.newest_usable_event(events)

    assert newest is not None
    assert newest["topic"] == "workflow.completed"
    assert newest["source"] == "mahavishnu"


def test_newest_usable_event_skips_hooks_and_heartbeats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    events = [
        _event(
            source="hook",
            topic="bodai.hooks.post_tool_use",
            timestamp="2026-12-20T09:00:00Z",
        ),
        _event(
            source="session-buddy",
            topic="session_buddy.publisher.heartbeat",
            timestamp="2026-12-20T08:00:00Z",
        ),
        _event(
            source="akosha",
            topic="pattern.detected",
            timestamp="2026-12-20T07:00:00Z",
        ),
    ]
    newest = penny.newest_usable_event(events)

    assert newest is not None
    assert newest["topic"] == "pattern.detected"


def test_newest_tie_breaks_by_source_and_message_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    same_time = "2026-12-20T07:00:00Z"
    events = [
        _event(source="akosha", topic="a", timestamp=same_time, message_id="1-0"),
        _event(source="crackerjack", topic="c", timestamp=same_time, message_id="1-0"),
        _event(source="crackerjack", topic="d", timestamp=same_time, message_id="2-0"),
    ]
    newest = penny.newest_usable_event(events)

    assert newest is not None
    assert newest["topic"] == "d"


def test_last_fragment_formats_local_time_and_caps_at_24_cells(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    events = [_event(timestamp="2026-12-20T07:42:00+00:00", topic="workflow.completed")]
    snapshot = _seeded_activity_snapshot(penny, events, now=100.0)
    stamp = datetime(2026, 12, 20, 7, 42, tzinfo=UTC).astimezone().strftime("%H:%M")

    fragment = penny.last_fragment(snapshot, now=100.0)
    assert fragment.startswith(f"last {stamp} crackerjack")
    assert penny.cell_len(fragment) <= 24

    long_event = [
        _event(
            source="crackerjack",
            topic="workflow.completed.with.a.very.long.topic",
            timestamp="2026-12-20T07:42:00+00:00",
        )
    ]
    long_snapshot = _seeded_activity_snapshot(penny, long_event, now=100.0)
    long_fragment = penny.last_fragment(long_snapshot, now=100.0)
    assert penny.cell_len(long_fragment) <= 24
    assert long_fragment.endswith("…")


def test_last_fragment_stale_missing_or_error_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    assert penny.last_fragment(penny._Snapshot(), now=100.0) == ""

    snapshot = _seeded_activity_snapshot(penny, [_event()], now=100.0)
    assert penny.last_fragment(snapshot, now=190.0) != ""
    assert penny.last_fragment(snapshot, now=190.001) == ""

    snapshot.fail_activity(
        snapshot.activity_generation, "activity: RuntimeError: x", 101.0
    )
    assert penny.last_fragment(snapshot, now=101.0) == ""


def test_last_fragment_sanitizes_control_and_wide_characters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    evil = _event(
        source="\x1b]0;title\x07evil",
        topic="task\r\nnew\x1b[31mline",
        timestamp="2026-12-20T07:42:00+00:00",
    )
    snapshot = _seeded_activity_snapshot(penny, [evil], now=100.0)
    fragment = penny.last_fragment(snapshot, now=100.0)

    for control in ("\x1b", "\x07", "\r", "\n"):
        assert control not in fragment
    assert penny.cell_len(fragment) <= 24

    wide = _event(
        source="akosha",
        topic="运行任务运行任务运行任务运行任务",
        timestamp="2026-12-20T07:42:00+00:00",
    )
    wide_snapshot = _seeded_activity_snapshot(penny, [wide], now=100.0)
    wide_fragment = penny.last_fragment(wide_snapshot, now=100.0)
    assert penny.cell_len(wide_fragment) <= 24
    assert wide_fragment.endswith("…")


def test_sanitize_escapes_controls_and_collapses_line_breaks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    cleaned = penny._sanitize("\x1b]0;title\x07 a\r\nb\tc")
    assert "\x1b" not in cleaned
    assert "\x07" not in cleaned
    assert "\r" not in cleaned and "\n" not in cleaned and "\t" not in cleaned
    assert "a b c" in cleaned


def test_truncate_cells_respects_wide_characters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    text = "运行任务运行任务"
    cut = penny._truncate_cells(text, 9)
    assert penny.cell_len(cut) <= 9
    assert cut.endswith("…")
    assert penny._truncate_cells("abc", 3) == "abc"
    assert penny._truncate_cells("abc", 0) == ""
    assert penny._truncate_cells("abc", 1) == "…"


def test_activity_rows_newest_first_limit_eight_allowlist_and_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    events = [
        _event(
            source=f"source{i}",
            topic=f"topic.{i}",
            timestamp=f"2026-12-20T07:{i:02d}:00+00:00",
            message_id=f"{10 + i}-0",
            payload={"status": "ok", "secret_token": "nope", "extra": "no"},
        )
        for i in range(10)
    ]
    events.append(
        _event(
            source="hook",
            topic="bodai.hooks.post_tool_use",
            timestamp="2026-12-20T09:00:00+00:00",
        )
    )
    read = _activity_read(penny, events, scanned=11)
    rows = penny.activity_rows(read)

    assert len(rows) == 8
    assert rows[0][2] == "topic.9"
    assert rows[-1][2] == "topic.2"
    for _time, source, topic, summary in rows:
        assert not topic.startswith("bodai.hooks.")
        assert summary == "status=ok"
        assert "secret" not in summary and "extra" not in summary
        assert source != "hook"


def test_activity_rows_cap_value_at_32_cells_and_sanitize(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    events = [
        _event(
            source="mahavishnu",
            topic="workflow.completed",
            payload={"workflow_id": "w" * 80, "status": "o\x1b[31mk"},
        )
    ]
    rows = penny.activity_rows(_activity_read(penny, events))
    (_time, _source, _topic, summary) = rows[0]

    assert "\x1b" not in summary
    workflow_part = next(p for p in summary.split() if p.startswith("workflow_id="))
    assert penny.cell_len(workflow_part) <= len("workflow_id=") + 32
    assert "workflow_id=" in summary


def test_activity_text_lines_aligns_columns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    lines = penny.activity_text_lines(
        [
            ("07:42", "akosha", "workflow.completed", "status=ok"),
            ("07:39", "crackerjack", "stage.completed", ""),
        ]
    )
    assert lines[0] == (
        "07:42  "
        + "akosha".ljust(len("crackerjack"))
        + "  workflow.completed  status=ok"
    )
    assert lines[1] == "07:39  crackerjack  stage.completed"


# ---------------------------------------------------------------------------
# Client result normalization and readers' shapes
# ---------------------------------------------------------------------------


@dataclass
class _Nested:
    source: str
    events: list[str]


@dataclass
class _Root:
    sources: list[_Nested]
    envelope_count: int
    bus_reachable: bool
    status: str | None = None
    error_code: str | None = None


class _Result:
    def __init__(
        self,
        *,
        data: object = None,
        structured_content: object = None,
        is_error: bool = False,
    ) -> None:
        self.data = data
        self.structured_content = structured_content
        self.is_error = is_error


def test_normalize_client_result_converts_root_dataclasses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    result = _Result(
        data=_Root(
            sources=[_Nested(source="akosha", events=["e"])],
            envelope_count=1,
            bus_reachable=True,
        )
    )
    normalized = penny._normalize_client_result(result)

    assert normalized["sources"] == [{"source": "akosha", "events": ["e"]}]
    assert normalized["status"] is None
    assert normalized["error_code"] is None
    assert normalized["bus_reachable"] is True


def test_normalize_client_result_treats_denials_and_errors_as_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)

    with pytest.raises(penny._ReadError, match="denied"):
        penny._normalize_client_result(
            _Result(
                data={
                    "status": "error",
                    "error_code": "PERMISSION_DENIED",
                    "sources": [],
                }
            )
        )
    with pytest.raises(penny._ReadError, match="denied"):
        penny._normalize_client_result(_Result(data={"error_code": "AUTH_REQUIRED"}))
    with pytest.raises(penny._ReadError):
        penny._normalize_client_result(_Result(data=None, is_error=True))
    with pytest.raises(penny._ReadError, match="empty"):
        penny._normalize_client_result(_Result())
    with pytest.raises(penny._ReadError, match="shape"):
        penny._normalize_client_result(_Result(data=["not", "a", "mapping"]))

    fallback = penny._normalize_client_result(
        _Result(data=None, structured_content={"sources": []})
    )
    assert fallback == {"sources": []}

    # The ecosystem report's ``status`` is its health verdict, not a denial.
    fleet_report = penny._normalize_client_result(
        _Result(data={"status": "ok", "services": {}, "errors": []}),
        check_status=False,
    )
    assert fleet_report["status"] == "ok"
    with pytest.raises(penny._ReadError, match="denied"):
        penny._normalize_client_result(
            _Result(data={"status": "error", "services": {}}), check_status=False
        )
    with pytest.raises(penny._ReadError, match="denied"):
        penny._normalize_client_result(
            _Result(data={"status": "ok", "error_code": "PERMISSION_DENIED"}),
            check_status=False,
        )


async def test_readers_call_the_mcp_tools_with_the_bounded_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    calls: list[tuple[str | None, str | None, str, object]] = []
    results: dict[str, object] = {
        "mahavishnu_ecosystem_status": {
            "status": "ok",
            "services": {
                name: {"status": "ok", "reachable": True} for name in FLEET_ORDER
            },
            "configured_services": list(FLEET_ORDER),
            "errors": [],
        },
        "mahavishnu_get_bodai_status": {
            "sources": [],
            "envelope_count": 0,
            "bus_reachable": True,
            "scanned": 0,
            "truncated": False,
        },
    }

    class FakeClient:
        def __init__(self, url: str, auth: object = None) -> None:
            self.url = url
            self.auth = auth

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *exc: object) -> bool:
            return False

        async def call_tool(self, name: str, args: object) -> object:
            calls.append((self.url, self.auth, name, args))
            return _Result(data=results[name])

    import fastmcp

    monkeypatch.setattr(fastmcp, "Client", FakeClient)
    monkeypatch.delenv("MAHAVISHNU_OPERATOR_CREDENTIAL", raising=False)

    read = await penny._read_fleet()
    assert read.complete is True
    assert list(read.services) == list(FLEET_ORDER)
    url, auth, name, args = calls[0]
    assert url == "http://127.0.0.1:8680/mcp"
    assert auth is None
    assert name == "mahavishnu_ecosystem_status"
    assert args == {
        "sections": ["services", "errors"],
        "timeout_per_section_ms": 6000,
    }

    monkeypatch.setenv("MAHAVISHNU_OPERATOR_CREDENTIAL", "operator-token")
    activity = await penny._read_activity()
    assert activity.bus_reachable is True
    _url, auth, name, args = calls[1]
    assert auth == "operator-token"
    assert name == "mahavishnu_get_bodai_status"
    assert args == {
        "count": 100,
        "exclude_topic_prefixes": [
            "bodai.hooks.",
            "session_buddy.publisher.heartbeat",
        ],
    }


async def test_readers_raise_read_error_for_denied_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    import fastmcp

    class FakeClient:
        def __init__(self, url: str, auth: object = None) -> None:
            pass

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *exc: object) -> bool:
            return False

        async def call_tool(self, name: str, args: object) -> object:
            return _Result(
                data={
                    "status": "error",
                    "error": "Authentication required",
                    "error_code": "AUTH_IDENTITY_UNVERIFIED",
                }
            )

    monkeypatch.setattr(fastmcp, "Client", FakeClient)

    with pytest.raises(penny._ReadError, match="denied"):
        await penny._read_fleet()
    with pytest.raises(penny._ReadError, match="denied"):
        await penny._read_activity()


def test_parse_activity_read_shapes(monkeypatch: pytest.MonkeyPatch) -> None:
    penny = _load_penny(monkeypatch)
    data = {
        "sources": [
            {
                "source": "akosha",
                "events": [
                    {
                        "message_id": "1-0",
                        "topic": "t",
                        "timestamp": "2026-12-20T07:42:00+00:00",
                        "source": "akosha",
                        "payload": {"status": "ok"},
                    }
                ],
            }
        ],
        "envelope_count": 1,
        "bus_reachable": True,
        "scanned": 4,
        "truncated": True,
    }
    read = penny.parse_activity_read(data)

    assert read.bus_reachable is True
    assert read.scanned == 4
    assert read.truncated is True
    assert len(read.events) == 1

    defaults = penny.parse_activity_read(
        {"sources": [], "envelope_count": 0, "bus_reachable": False}
    )
    assert defaults.scanned == 0
    assert defaults.truncated is False
    assert defaults.bus_reachable is False

    with pytest.raises(penny._ReadError, match="sources"):
        penny.parse_activity_read({"sources": {}, "bus_reachable": True})
    with pytest.raises(penny._ReadError, match="bus_reachable"):
        penny.parse_activity_read({"sources": []})
    with pytest.raises(penny._ReadError, match="scanned"):
        penny.parse_activity_read(
            {"sources": [], "bus_reachable": True, "scanned": "4"}
        )
    with pytest.raises(penny._ReadError, match="truncated"):
        penny.parse_activity_read(
            {"sources": [], "bus_reachable": True, "truncated": "no"}
        )
    with pytest.raises(penny._ReadError, match="source entry"):
        penny.parse_activity_read({"sources": [{}], "bus_reachable": True})
    with pytest.raises(penny._ReadError, match="event entry"):
        penny.parse_activity_read(
            {
                "sources": [{"source": "a", "events": [{"topic": 1}]}],
                "bus_reachable": True,
            }
        )


def test_redacted_error_never_leaks_the_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    monkeypatch.setenv("MAHAVISHNU_OPERATOR_CREDENTIAL", "super-secret-token-value")
    message = penny._redacted_error(
        "activity", RuntimeError("boom super-secret-token-value")
    )

    assert message.startswith("activity: RuntimeError:")
    assert "super-secret-token-value" not in message
    assert "<redacted>" in message


# ---------------------------------------------------------------------------
# Snapshot generation guards
# ---------------------------------------------------------------------------


def test_snapshot_generation_prevents_older_fleet_read_overwrite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    snapshot = penny._Snapshot()
    older = snapshot.begin_fleet(1.0)
    newer = snapshot.begin_fleet(2.0)

    assert snapshot.fleet_started == 2.0
    stale_read = _fleet_read(penny, {"mahavishnu": ("unhealthy", True)}, ["mahavishnu"])
    fresh_read = _fleet_read(penny, {"mahavishnu": ("ok", True)}, ["mahavishnu"])

    assert snapshot.apply_fleet(older, stale_read, 3.0) is False
    assert snapshot.services == {}
    assert snapshot.apply_fleet(newer, fresh_read, 3.0) is True
    assert snapshot.services == {"mahavishnu": ("ok", True)}
    assert snapshot.services_complete is True
    assert snapshot.fleet_started is None

    # A stale failure must not clobber a newer success either.
    assert snapshot.fail_fleet(older, "fleet: RuntimeError: old", 4.0) is False
    assert snapshot.services_complete is True
    assert snapshot.fleet_error is None


def test_snapshot_generation_prevents_older_activity_read_overwrite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    snapshot = penny._Snapshot()
    older = snapshot.begin_activity(1.0)
    newer = snapshot.begin_activity(2.0)
    old_event = _event(topic="old.event", timestamp="2026-12-20T06:00:00Z")
    new_event = _event(topic="new.event", timestamp="2026-12-20T07:00:00Z")

    old_read = _activity_read(penny, [old_event])
    new_read = _activity_read(penny, [new_event])

    assert snapshot.apply_activity(older, old_read, old_event, 3.0) is False
    assert snapshot.last_event is None
    assert snapshot.apply_activity(newer, new_read, new_event, 3.0) is True
    assert snapshot.last_event is not None
    assert snapshot.last_event["topic"] == "new.event"
    assert snapshot.fail_activity(older, "activity: RuntimeError: old", 4.0) is False
    assert snapshot.activity_error is None


def test_failed_activity_does_not_clear_fleet_and_vice_versa(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    snapshot = _seeded_fleet_snapshot(penny, now=100.0)
    snapshot.fail_activity(
        snapshot.begin_activity(101.0), "activity: TimeoutError", 102.0
    )
    assert penny.fleet_fragment(snapshot, now=102.0) == "fleet 6/6"

    activity_snapshot = _seeded_activity_snapshot(penny, [_event()], now=100.0)
    activity_snapshot.fail_fleet(
        activity_snapshot.begin_fleet(101.0), "fleet: TimeoutError", 102.0
    )
    assert penny.last_fragment(activity_snapshot, now=102.0) != ""


# ---------------------------------------------------------------------------
# Gating, footer segments, and refresh lifecycle
# ---------------------------------------------------------------------------


def test_penny_declares_session_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    penny = _load_penny(monkeypatch)
    assert penny.Penny.scope == "session"


def test_status_segments_gated_on_interactive_predicate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    monkeypatch.delenv("PENNY_LAUNCH", raising=False)
    monkeypatch.setattr(penny.sys, "stdin", _Stdin(tty=True))
    plugin = penny.Penny(_host(terminal=True), None)
    assert plugin.get_status_segments() == []

    _interactive_env(monkeypatch, penny, tty=False)
    assert plugin.get_status_segments() == []

    _interactive_env(monkeypatch, penny, tty=True)
    plugin_web = penny.Penny(_host(terminal=False), None)
    assert plugin_web.get_status_segments() == []

    _interactive_env(monkeypatch, penny, tty=True)
    assert len(plugin.get_status_segments()) == 2


def test_status_segments_read_snapshot_and_never_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    _interactive_env(monkeypatch, penny)
    monkeypatch.setattr(penny.time, "monotonic", lambda: 1000.0)
    plugin = penny.Penny(_host(terminal=True), None)
    fleet_segment, last_segment = plugin.get_status_segments()

    assert fleet_segment() == "fleet ?"
    assert last_segment() == ""

    plugin._snapshot = _seeded_fleet_snapshot(penny, now=1000.0)
    plugin._snapshot.apply_activity(
        plugin._snapshot.begin_activity(1000.0),
        _activity_read(penny, [_event(timestamp=datetime.now(UTC).isoformat())]),
        _event(timestamp=datetime.now(UTC).isoformat()),
        1000.0,
    )
    fleet_segment, last_segment = plugin.get_status_segments()
    assert fleet_segment() == "fleet 6/6"
    assert last_segment().startswith("last ")

    broken = penny._Snapshot()
    broken.services = "not-a-dict"  # type: ignore[assignment]
    broken.configured_services = 123  # type: ignore[assignment]
    broken.fleet_at = 1000.0
    broken.services_complete = True
    broken.last_event = object()  # type: ignore[assignment]
    broken.event_at = 1000.0
    plugin._snapshot = broken
    fleet_segment, last_segment = plugin.get_status_segments()
    assert fleet_segment() == "fleet ?"
    assert last_segment() == ""


def test_commands_gated_on_penny_launch(monkeypatch: pytest.MonkeyPatch) -> None:
    penny = _load_penny(monkeypatch)
    monkeypatch.delenv("PENNY_LAUNCH", raising=False)
    plugin = penny.Penny(_host(), None)
    assert plugin.get_commands() == []

    _interactive_env(monkeypatch, penny)
    names = [command.name for command in plugin.get_commands()]
    assert names[:2] == ["fleet", "activity"]
    activity = next(c for c in plugin.get_commands() if c.name == "activity")
    assert activity.live is True


def test_start_refresh_is_idempotent_and_gated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def body() -> None:
        penny = _load_penny(monkeypatch)
        monkeypatch.delenv("PENNY_LAUNCH", raising=False)
        plugin = penny.Penny(_host(), None)
        assert plugin._start_refresh() is None

        _interactive_env(monkeypatch, penny)

        async def idle() -> None:
            await asyncio.sleep(30)

        monkeypatch.setattr(plugin, "_refresh_loop", idle)
        first = plugin._start_refresh()
        second = plugin._start_refresh()
        assert first is not None
        assert second is first
        await plugin.on_session_end()
        assert plugin._refresh_task is None
        assert first.cancelled()

        restarted = plugin._start_refresh()
        assert restarted is not None and restarted is not first
        await plugin.on_session_end()

    asyncio.run(body())


def test_refresh_once_updates_both_slices_and_does_not_stack(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def body() -> None:
        penny = _load_penny(monkeypatch)
        plugin = penny.Penny(_host(), None)
        gate = asyncio.Event()
        fleet_calls = 0
        activity_calls = 0
        read = _fleet_read(penny, _services_all_ok())
        events = [_event()]

        async def slow_fleet() -> Any:
            nonlocal fleet_calls
            fleet_calls += 1
            await gate.wait()
            return read

        async def fast_activity() -> Any:
            nonlocal activity_calls
            activity_calls += 1
            return _activity_read(penny, events)

        monkeypatch.setattr(penny, "_read_fleet", slow_fleet)
        monkeypatch.setattr(penny, "_read_activity", fast_activity)

        first = asyncio.create_task(plugin.refresh_once())
        await asyncio.sleep(0)
        await plugin.refresh_once()  # in flight: returns immediately, no stacking
        gate.set()
        await first

        assert fleet_calls == 1
        assert activity_calls == 1
        assert plugin._snapshot.services_complete is True
        assert plugin._snapshot.last_event is not None
        assert plugin._snapshot.last_event["topic"] == "workflow.completed"
        assert plugin._snapshot.activity_scanned == 1
        assert plugin._refresh_in_flight is False

    asyncio.run(body())


def test_refresh_failures_are_recorded_and_warned_once_redacted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def body() -> None:
        penny = _load_penny(monkeypatch)
        monkeypatch.setenv("MAHAVISHNU_OPERATOR_CREDENTIAL", "credential-value-xyz")
        host = _host()
        plugin = penny.Penny(host, None)

        async def failing_fleet() -> Any:
            raise RuntimeError("connection refused credential-value-xyz")

        async def failing_activity() -> Any:
            raise TimeoutError("timed out")

        monkeypatch.setattr(penny, "_read_fleet", failing_fleet)
        monkeypatch.setattr(penny, "_read_activity", failing_activity)

        await plugin.refresh_once()
        assert plugin._snapshot.fleet_error is not None
        assert "fleet: RuntimeError" in plugin._snapshot.fleet_error
        assert "credential-value-xyz" not in plugin._snapshot.fleet_error
        assert plugin._snapshot.activity_error == "activity: TimeoutError: timed out"
        assert penny.fleet_fragment(plugin._snapshot) == "fleet ?"
        assert penny.last_fragment(plugin._snapshot) == ""
        assert host._warned and all(
            "credential-value-xyz" not in w for w in host._warned
        )

        warnings_before = len(host._warned)
        await plugin.refresh_once()
        assert len(host._warned) == warnings_before

    asyncio.run(body())


def test_refresh_loop_never_leaves_an_unhandled_task_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def body() -> None:
        penny = _load_penny(monkeypatch)
        host = _host()
        plugin = penny.Penny(host, None)
        calls = 0

        async def boom() -> None:
            nonlocal calls
            calls += 1
            raise RuntimeError("boom")

        monkeypatch.setattr(plugin, "refresh_once", boom)
        task = asyncio.create_task(plugin._refresh_loop())
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert calls >= 1
        assert host._warned
        assert host._warned[0].startswith("refresh: RuntimeError")

    asyncio.run(body())


def test_on_session_start_starts_refresh_before_welcome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def body() -> None:
        penny = _load_penny(monkeypatch)
        _interactive_env(monkeypatch, penny)
        host = _host()
        plugin = penny.Penny(host, None)
        seen: dict[str, object] = {}

        async def idle() -> None:
            await asyncio.sleep(30)

        async def fake_welcome(*args: object, **kwargs: object) -> None:
            seen["task"] = plugin._refresh_task

        async def fake_brief() -> None:
            return None

        monkeypatch.setattr(plugin, "_refresh_loop", idle)
        monkeypatch.setattr(penny, "_show_welcome", fake_welcome)
        monkeypatch.setattr(penny, "_continuity_brief", fake_brief)

        await plugin.on_session_start(types.SimpleNamespace())

        task = seen.get("task")
        assert isinstance(task, asyncio.Task)
        assert plugin._refresh_task is task or plugin._refresh_task is None
        await plugin.on_session_end()
        assert task.cancelled() or task.done()

    asyncio.run(body())


def test_on_session_end_handles_no_task_and_awaiting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def body() -> None:
        penny = _load_penny(monkeypatch)
        plugin = penny.Penny(_host(), None)
        await plugin.on_session_end()

        task = asyncio.create_task(asyncio.sleep(30))
        plugin._refresh_task = task
        await plugin.on_session_end()
        assert task.cancelled()
        assert plugin._refresh_task is None

    asyncio.run(body())


# ---------------------------------------------------------------------------
# /fleet and /activity command handlers
# ---------------------------------------------------------------------------


async def test_show_fleet_terminal_renders_panel_and_refreshes_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    host = _host(terminal=True)
    plugin = penny.Penny(host, None)
    services = _services_all_ok()
    services["oneiric"] = ("warming_up", True)

    async def fake_read() -> Any:
        return _fleet_read(penny, services)

    monkeypatch.setattr(penny, "_read_fleet", fake_read)
    result = await plugin._show_fleet([])

    assert result == ""
    assert host.console.printed
    assert plugin._snapshot.services_complete is True
    assert penny.fleet_fragment(plugin._snapshot) == "fleet 5/6 !Oneiric"


async def test_show_fleet_non_terminal_returns_aligned_plain_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    host = _host(terminal=False)
    plugin = penny.Penny(host, None)
    services = _services_all_ok()
    services["oneiric"] = ("degraded", True)

    async def fake_read() -> Any:
        return _fleet_read(penny, services)

    monkeypatch.setattr(penny, "_read_fleet", fake_read)
    result = await plugin._show_fleet([])

    assert host.console.printed == []
    lines = result.splitlines()
    assert lines[0] == "Bodai ecosystem · fleet health"
    label_width = len("Session-Buddy")
    assert lines[1] == "Mahavishnu".ljust(label_width) + "  ok"
    assert lines[2] == "Session-Buddy".ljust(label_width) + "  ok"
    assert lines[5] == "Oneiric".ljust(label_width) + "  warn"
    assert lines[6] == "Bodai-Kit".ljust(label_width) + "  ok"


async def test_show_fleet_reports_incomplete_snapshot_and_missing_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    host = _host(terminal=False)
    plugin = penny.Penny(host, None)
    services = _services_all_ok()
    del services["oneiric"]

    async def fake_read() -> Any:
        return _fleet_read(
            penny,
            services,
            errors=[{"section": "services", "message": "cut off"}],
            complete=False,
        )

    monkeypatch.setattr(penny, "_read_fleet", fake_read)
    result = await plugin._show_fleet([])

    assert "Oneiric" in result and " unk" in result
    assert "Incomplete snapshot: 1 section error(s)." in result
    assert plugin._snapshot.services_complete is False
    assert penny.fleet_fragment(plugin._snapshot) == "fleet ?"


async def test_show_fleet_absent_configured_services_falls_back_and_marks_incomplete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    host = _host(terminal=False)
    plugin = penny.Penny(host, None)
    data = {
        "services": {
            "akosha": {"status": "ok", "reachable": True},
            "mahavishnu": {"status": "ok", "reachable": True},
        },
        "errors": [],
    }

    async def fake_read() -> Any:
        return penny.parse_fleet_read(data)

    monkeypatch.setattr(penny, "_read_fleet", fake_read)
    result = await plugin._show_fleet([])
    lines = result.splitlines()

    label_width = len("Mahavishnu")
    assert lines[1] == "Akosha".ljust(label_width) + "  ok"
    assert lines[2] == "Mahavishnu".ljust(label_width) + "  ok"
    assert "Incomplete snapshot" in result
    assert plugin._snapshot.services_complete is False


async def test_show_fleet_reports_unavailable_and_records_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    host = _host(terminal=True)
    plugin = penny.Penny(host, None)

    async def failing() -> Any:
        raise RuntimeError("down")

    monkeypatch.setattr(penny, "_read_fleet", failing)
    first = await plugin._show_fleet([])
    second = await plugin._show_fleet([])

    assert first == "Fleet: snapshot unavailable (RuntimeError)."
    assert second == first
    assert plugin._snapshot.fleet_error is not None
    assert penny.fleet_fragment(plugin._snapshot) == "fleet ?"
    assert len(host._warned) == 1


async def test_show_fleet_empty_report_and_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    plugin = penny.Penny(_host(terminal=False), None)

    assert await plugin._show_fleet(["extra"]) == "Usage: /fleet"

    async def empty_read() -> Any:
        return penny._FleetRead(
            services={}, configured_services=(), errors=[], complete=False
        )

    monkeypatch.setattr(penny, "_read_fleet", empty_read)
    assert (
        await plugin._show_fleet([])
        == "Fleet: Mahavishnu returned no service health data."
    )


async def test_show_activity_states(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    plugin = penny.Penny(_host(terminal=False), None)

    assert await plugin._show_activity(["extra"]) == "Usage: /activity"

    async def run_with(read: Any) -> str:
        async def fake_read() -> Any:
            return read

        monkeypatch.setattr(penny, "_read_activity", fake_read)
        return await plugin._show_activity([])

    events = [
        _event(
            source="mahavishnu",
            topic="stage.completed",
            timestamp="2026-12-20T07:39:00Z",
        ),
        _event(
            source="crackerjack",
            topic="workflow.completed",
            timestamp="2026-12-20T07:42:00Z",
        ),
        _event(
            source="hook",
            topic="bodai.hooks.post_tool_use",
            timestamp="2026-12-20T07:45:00Z",
        ),
        _event(
            source="session-buddy",
            topic="session_buddy.publisher.heartbeat",
            timestamp="2026-12-20T07:46:00Z",
        ),
    ]

    rendered = await run_with(_activity_read(penny, events, scanned=4))
    lines = rendered.splitlines()
    assert lines[0] == "Bodai ecosystem · recent activity"
    assert "crackerjack" in lines[1] and "workflow.completed" in lines[1]
    assert lines[1].startswith(
        datetime(2026, 12, 20, 7, 42, tzinfo=UTC).astimezone().strftime("%H:%M")
    )
    assert lines[2].startswith(
        datetime(2026, 12, 20, 7, 39, tzinfo=UTC).astimezone().strftime("%H:%M")
    )
    assert len(lines) == 3
    assert "bodai.hooks" not in rendered
    assert "heartbeat" not in rendered

    empty = await run_with(_activity_read(penny, [], scanned=0))
    assert empty == "Activity: no recent events."

    non_hook = await run_with(
        _activity_read(
            penny,
            [_event(source="hook", topic="bodai.hooks.post_tool_use")],
            scanned=50,
        )
    )
    assert non_hook == "Activity: no recent non-hook events."

    truncated = await run_with(
        _activity_read(
            penny,
            [_event(source="hook", topic="bodai.hooks.post_tool_use")],
            scanned=20001,
            truncated=True,
        )
    )
    assert truncated == (
        "Activity: no recent non-hook events (scanned window truncated)."
    )

    unreachable = await run_with(
        _activity_read(penny, [], bus_reachable=False, scanned=0)
    )
    assert unreachable == "Activity: event bus unavailable."
    assert plugin._snapshot.bus_reachable is False


async def test_show_activity_terminal_renders_panel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    host = _host(terminal=True)
    plugin = penny.Penny(host, None)

    async def fake_read() -> Any:
        return _activity_read(penny, [_event()], scanned=1)

    monkeypatch.setattr(penny, "_read_activity", fake_read)
    result = await plugin._show_activity([])

    assert result == ""
    assert host.console.printed
    assert plugin._snapshot.last_event is not None
    assert penny.last_fragment(plugin._snapshot).startswith("last ")


async def test_show_activity_denied_reports_configuration_when_credential_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    monkeypatch.delenv("MAHAVISHNU_OPERATOR_CREDENTIAL", raising=False)
    host = _host(terminal=False)
    plugin = penny.Penny(host, None)

    async def failing() -> Any:
        raise RuntimeError("Invalid structured content returned by tool")

    monkeypatch.setattr(penny, "_read_activity", failing)
    result = await plugin._show_activity([])

    assert result.startswith("Activity unavailable: configuration error")
    assert "MAHAVISHNU_OPERATOR_CREDENTIAL" in result
    assert "(RuntimeError)" in result
    assert plugin._snapshot.activity_error is not None
    assert host._warned and host._warned[0].startswith("activity: RuntimeError")

    monkeypatch.setenv("MAHAVISHNU_OPERATOR_CREDENTIAL", "credential-abc")
    with_credential = await plugin._show_activity([])
    assert with_credential == (
        "Activity unavailable: configuration or client error (RuntimeError)."
    )
    assert "credential-abc" not in with_credential
    assert "credential-abc" not in (plugin._snapshot.activity_error or "")


# ---------------------------------------------------------------------------
# 120-column footer visibility reference check
# ---------------------------------------------------------------------------


def test_warning_fragments_fit_the_footer_reference_at_120_columns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At 120 cols the fleet warning fragment and the last fragment are visible.

    The reference row uses default-field widths (activity, context,
    permissions, model) plus the plugins group and the ``" · "`` gaps:
    the seeded warning fragments must sum inside 120 cells.
    """
    penny = _load_penny(monkeypatch)
    services = _services_all_ok()
    services["oneiric"] = ("warming_up", True)
    fleet_snapshot = _seeded_fleet_snapshot(penny, services, now=100.0)
    fleet = penny.fleet_fragment(fleet_snapshot, now=100.0)
    assert fleet == "fleet 5/6 !Oneiric"

    activity_snapshot = _seeded_activity_snapshot(
        penny,
        [_event(source="crackerjack", topic="workflow.completed.stage")],
        now=100.0,
    )
    last = penny.last_fragment(activity_snapshot, now=100.0)
    assert last
    assert penny.cell_len(last) <= penny.LAST_FRAGMENT_MAX

    plugins_group = f"{fleet} | {last}"
    fixed_fields = {"activity": 11, "context": 12, "permissions": 6, "model": 12}
    gaps = 3 * (len(fixed_fields) + 1)
    total = penny.cell_len(plugins_group) + sum(fixed_fields.values()) + gaps
    assert total <= 120


# ---------------------------------------------------------------------------
# Launcher: /tasks token counts
# ---------------------------------------------------------------------------


def _load_launcher() -> types.ModuleType:
    return _load_module(_LAUNCHER, "pax_penny_launch_constellation_test")


def test_launcher_format_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    launcher = _load_launcher()

    assert launcher._format_tokens(0) == ""
    assert launcher._format_tokens(None) == ""
    assert launcher._format_tokens(-5) == ""
    assert launcher._format_tokens("12") == ""
    assert launcher._format_tokens(True) == ""
    assert launcher._format_tokens(42) == "42 tok"
    assert launcher._format_tokens(999) == "999 tok"
    assert launcher._format_tokens(1000) == "1.0k tok"
    assert launcher._format_tokens(12_400) == "12.4k tok"
    assert launcher._format_tokens(1_500_000) == "1.5m tok"


def _fake_theme() -> types.SimpleNamespace:
    return types.SimpleNamespace(
        ACCENT="#6B93FF",
        ERROR="#FF2424",
        MUTED="#8F888E",
        SUCCESS="#2CF54A",
        WARNING="#FFF566",
        INFO="#FFFFFF",
        THINKING="#6B93FF",
        color=lambda colour: colour,
        current=lambda: None,
        light_background=lambda: None,
        sgr=lambda colour: "\x1b[38;5;250m",
        truecolor=lambda: False,
    )


def _panel_tasks_module(launcher: types.ModuleType) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        Status=lambda activity: types.SimpleNamespace(activity=activity),
        Tasks=type("Tasks", (), {"_panel_row": lambda *args, **kwargs: ""}),
        format_duration=lambda seconds, started_at=None: "0s",
        task_report_agent=lambda name: "general-purpose" if name == "self" else name,
        terminal_text=lambda text, keep="": text,
        theme=_fake_theme(),
    )


def _panel_record(
    *,
    ident: str = "abc12345",
    status: str = "running",
    generation: int = 0,
    activity: str | None = "running: shell",
    outcome: str | None = None,
) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        agent_name="self",
        background=False,
        finished_at=None,
        id=ident,
        generation=generation,
        outcome=outcome,
        started_at=0.0,
        status=status,
    )


def test_launcher_panel_row_shows_token_count_between_mode_and_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launcher = _load_launcher()
    module = _panel_tasks_module(launcher)
    launcher._patch_tasks(module)
    tasks = module.Tasks()
    tasks.progress = {"abc12345": types.SimpleNamespace(activity="running: shell")}
    tasks._descends = lambda child, ident: False
    tasks._usage = lambda record: types.SimpleNamespace(total_tokens=12_400)
    record = _panel_record()

    row = tasks._panel_row(record, [record], depth=0, now=1.0, glyph="⠋")

    plain = _ANSI_RE.sub("", row)
    assert "general-purpose" in plain
    assert "· foreground · 12.4k tok · shell" in plain
    assert "running: shell" not in plain


def test_launcher_panel_row_omits_zero_and_unknown_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launcher = _load_launcher()
    module = _panel_tasks_module(launcher)
    launcher._patch_tasks(module)
    tasks = module.Tasks()
    tasks.progress = {}
    tasks._descends = lambda child, ident: False
    record = _panel_record(status="finished", outcome="ok")
    record.finished_at = 1.0

    # No usage attribute anywhere: the count is omitted, never an error.
    row = tasks._panel_row(record, [record], depth=0, now=1.0, glyph="✓")
    plain = _ANSI_RE.sub("", row)
    assert " tok" not in plain
    assert "· foreground · ok" in plain

    # Zero usage is omitted too.
    tasks._usage = lambda record: types.SimpleNamespace(total_tokens=0)
    tasks._penny_token_cache.clear()
    zero_row = tasks._panel_row(record, [record], depth=0, now=1.0, glyph="✓")
    assert " tok" not in _ANSI_RE.sub("", zero_row)


def test_launcher_panel_row_usage_cache_throttles_and_tracks_generation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launcher = _load_launcher()
    module = _panel_tasks_module(launcher)
    launcher._patch_tasks(module)
    tasks = module.Tasks()
    tasks.progress = {}
    tasks._descends = lambda child, ident: False
    calls: list[int] = []

    def usage(record: Any) -> Any:
        calls.append(record.generation)
        return types.SimpleNamespace(total_tokens=1500)

    tasks._usage = usage
    record = _panel_record(generation=1)
    clock = [100.0]
    monkeypatch.setattr(launcher.time, "monotonic", lambda: clock[0])

    tasks._panel_row(record, [record], depth=0, now=1.0, glyph="⠋")
    tasks._panel_row(record, [record], depth=0, now=1.0, glyph="⠋")
    assert calls == [1], "a running task's usage must be cached between paints"

    clock[0] += launcher.TOKEN_CACHE_TTL_SECONDS + 0.1
    tasks._panel_row(record, [record], depth=0, now=1.0, glyph="⠋")
    assert calls == [1, 1], "the cached total refreshes after the TTL"

    record.generation = 2
    tasks._panel_row(record, [record], depth=0, now=1.0, glyph="⠋")
    assert calls == [1, 1, 2], "a new generation re-reads and drops the old entry"
    assert set(tasks._penny_token_cache) == {("abc12345", 2)}

    settled = _panel_record(
        ident="settled1", status="finished", outcome="ok", generation=1
    )
    settled.finished_at = 1.0
    clock[0] += 1000.0
    tasks._panel_row(settled, [settled], depth=0, now=1.0, glyph="✓")
    tasks._panel_row(settled, [settled], depth=0, now=1.0, glyph="✓")
    assert calls.count(1) == 3, "a settled task's total stays cached past the TTL"


def test_launcher_panel_row_falls_back_to_info_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launcher = _load_launcher()
    module = _panel_tasks_module(launcher)
    launcher._patch_tasks(module)
    tasks = module.Tasks()
    tasks.progress = {}
    tasks._descends = lambda child, ident: False
    tasks.info = lambda record: types.SimpleNamespace(
        usage=types.SimpleNamespace(total_tokens=2_300)
    )
    record = _panel_record()

    row = tasks._panel_row(record, [record], depth=0, now=1.0, glyph="⠋")

    assert "· foreground · 2.3k tok · " in _ANSI_RE.sub("", row)


class _TaskRow:
    def __init__(self, info: object, tool: object = None) -> None:
        self.tool = tool
        self.depth = 0
        self.info = info


def _task_view_module() -> types.SimpleNamespace:
    return types.SimpleNamespace(
        theme=_fake_theme(),
        ToolRow=type("ToolRow", (), {}),
        _SETTLED={"ok": ("✓", "#2CF54A"), "error": ("✗", "#FF2424")},
        format_duration=lambda seconds, started_at=None: "41s",
        terminal_text=lambda text, keep="": text,
        datetime=datetime,
        UTC=UTC,
        time=types.SimpleNamespace(time=lambda: 1.0),
        _RESET="\x1b[0m",
        cell_len=rich_cell_len,
    )


def _row_info(
    *,
    agent: str = "general-purpose",
    status: str = "running",
    activity: str = "running: shell",
    outcome: str | None = None,
    total_tokens: int | None = 12_400,
) -> types.SimpleNamespace:
    usage = (
        None
        if total_tokens is None
        else types.SimpleNamespace(total_tokens=total_tokens)
    )
    return types.SimpleNamespace(
        agent=agent,
        id="a1b2c3d4e5f6",
        status=status,
        activity=activity,
        outcome=outcome,
        background=False,
        resumable=False,
        started_at=datetime(2026, 1, 1, tzinfo=UTC),
        finished_at=None,
        usage=usage,
        backgroundable=False,
    )


def test_launcher_task_view_row_lines_show_tokens_on_second_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launcher = _load_launcher()
    module = _task_view_module()
    launcher._patch_task_view(module)
    row = _TaskRow(_row_info())

    head, second = module._row_lines(row, selected=False, frame="⠋", width=34)

    assert "general-purpose a1b2c3d4" in _ANSI_RE.sub("", head)
    assert "[" not in _ANSI_RE.sub("", head)
    assert "41s" in head
    assert second.endswith("· 12.4k tok\x1b[0m")
    plain = _ANSI_RE.sub("", second)
    assert module.cell_len(plain) <= 34


def test_launcher_task_view_row_lines_omit_tokens_when_unknown_or_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launcher = _load_launcher()
    module = _task_view_module()
    launcher._patch_task_view(module)

    for tokens in (None, 0):
        info = _row_info(total_tokens=tokens)
        row = _TaskRow(info)
        _head, second = module._row_lines(row, selected=False, frame="⠋", width=34)
        assert "tok" not in second


def test_launcher_task_view_row_lines_omit_tokens_before_overflowing_sidebar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launcher = _load_launcher()
    module = _task_view_module()
    launcher._patch_task_view(module)
    info = _row_info(activity="running: shell-with-args")
    row = _TaskRow(info)

    _head, second = module._row_lines(row, selected=False, frame="⠋", width=34)

    # The state fits the 34-column sidebar; the token suffix would overflow it.
    assert "tok" not in second
    plain = _ANSI_RE.sub("", second)
    assert "shell-with-args" in plain
    assert module.cell_len(plain) <= 34


def test_launcher_task_view_row_lines_measure_wide_state_with_cells(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launcher = _load_launcher()
    module = _task_view_module()
    launcher._patch_task_view(module)
    info = _row_info(agent="运行代理", activity="运行中")
    row = _TaskRow(info)

    _head, second = module._row_lines(row, selected=False, frame="⠋", width=34)

    plain = _ANSI_RE.sub("", second)
    assert module.cell_len(plain) <= 34
    # 4 + 6 cells state + 12 cells suffix = 22 cells, so the suffix fits.
    assert "12.4k tok" in second


def test_launcher_task_view_sidebar_width_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The 34-column sidebar is dropped below 72 terminal columns."""
    launcher = _load_launcher()
    module = _task_view_module()
    launcher._patch_task_view(module)
    row = _TaskRow(_row_info())

    def sidebar_width(terminal_width: int) -> int:
        return 34 if terminal_width >= 72 else 0

    for terminal_width in (71, 72, 100, 120):
        width = sidebar_width(terminal_width)
        if width == 0:
            # The sidebar is hidden entirely below 72 columns.
            assert terminal_width < 72
            continue
        assert width == 34
        _head, second = module._row_lines(row, selected=False, frame="⠋", width=width)
        plain = _ANSI_RE.sub("", second)
        assert module.cell_len(plain) <= 34
        assert "12.4k tok" in second


def test_launcher_task_view_settled_row_and_background_mode_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launcher = _load_launcher()
    module = _task_view_module()
    launcher._patch_task_view(module)
    info = _row_info(status="finished", outcome="ok", activity="thinking")
    info.background = True
    info.finished_at = datetime(2026, 1, 1, 0, 0, 41, tzinfo=UTC)
    row = _TaskRow(info)

    head, second = module._row_lines(row, selected=False, frame="⠋", width=34)

    assert "✓" in head
    assert "· 12.4k tok" in second
    plain = _ANSI_RE.sub("", second)
    assert module.cell_len(plain) <= 34


def test_colors_commands_registered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    _interactive_env(monkeypatch, penny)
    plugin = penny.Penny(_host(), None)

    commands = {command.name: command for command in plugin.get_commands()}

    assert "colors" in commands
    assert "palette" in commands
    assert commands["colors"].handler == plugin._cmd_colors
    assert commands["palette"].handler == plugin._cmd_colors


async def test_colors_plain_table_lists_all_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    _interactive_env(monkeypatch, penny)
    _install_colors_theme(monkeypatch)
    plugin = penny.Penny(_host(terminal=False), None)

    text = await plugin._cmd_colors([])

    lines = text.splitlines()
    assert lines[0] == "theme penny · 16 ANSI slots"
    assert lines[1] == "bg #000000 · fg #BBBBBB"
    assert lines[2].split() == ["Slot", "Hex", "Constant", "Role", "Use"]
    assert len(lines) == 19
    assert "AI_CYAN" in lines[7]
    assert "#22D3EE" in lines[7]
    assert "INFO" in lines[7]
    assert "PURPLE" in lines[9]
    assert "#9B77FF" in lines[9]
    assert "THINKING" in lines[9]


async def test_colors_terminal_renders_constant_in_its_colour(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    _interactive_env(monkeypatch, penny)
    _install_colors_theme(monkeypatch)
    plugin = penny.Penny(_host(terminal=True), None)

    assert await plugin._cmd_colors([]) == ""

    table = plugin.host.console.printed[0]
    assert isinstance(table, Table)
    columns = {column.header: list(column.cells) for column in table.columns}
    assert columns["Constant"][4].plain == "AI_CYAN"
    assert columns["Constant"][4].style == "#22D3EE"
    assert columns["Constant"][6].plain == "PURPLE"
    assert columns["Constant"][6].style == "#9B77FF"
    assert columns["Hex"][4].style == "#22D3EE"
    assert columns["Role"][4].plain == "INFO"


async def test_colors_set_and_reset_live(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    _interactive_env(monkeypatch, penny)
    palette, applied = _install_colors_theme(monkeypatch)
    host = _host(terminal=True)
    host.console.file = io.StringIO()
    plugin = penny.Penny(host, None)

    message = await plugin._cmd_colors(["AI_CYAN", "ff00aa"])
    assert "slot 4 (AI_CYAN/INFO)" in message
    assert palette.ansi[4] == "#FF00AA"
    assert applied[-1][0] == "penny"

    message = await plugin._cmd_colors(["set", "thinking", "#123456"])
    assert "slot 6" in message
    assert palette.ansi[6] == "#123456"

    message = await plugin._cmd_colors(["reset", "4"])
    assert "restored slot 4" in message
    assert palette.ansi[4] == "#22D3EE"
    assert palette.ansi[6] == "#123456"

    message = await plugin._cmd_colors(["reset"])
    assert "all 16" in message
    assert tuple(palette.ansi) == _PENNY_ANSI
    assert len(applied) == 4


async def test_colors_rejects_bad_input_and_default_theme(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    _interactive_env(monkeypatch, penny)
    _install_colors_theme(monkeypatch)
    plugin = penny.Penny(_host(terminal=False), None)

    assert await plugin._cmd_colors(["nope"]) == penny._COLOR_USAGE
    assert "not a hex colour" in await plugin._cmd_colors(["4", "nope"])
    assert "unknown slot" in await plugin._cmd_colors(["nope", "#123456"])
    assert "no live colour changes" in await plugin._cmd_colors(["reset"])

    theme = sys.modules["pydantic_ai_pax.ui.rendering.theme"]
    theme.current = lambda: None  # ty: ignore[missing-attribute]
    assert "current theme is default" in await plugin._cmd_colors([])


async def test_colors_save_and_unsave_persist_overrides(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    penny = _load_penny(monkeypatch)
    _interactive_env(monkeypatch, penny)
    _install_colors_theme(monkeypatch)
    path = tmp_path / "penny-colors.json"
    monkeypatch.setattr(penny, "_COLOR_OVERRIDES_PATH", path)
    host = _host(terminal=True)
    host.console.file = io.StringIO()
    plugin = penny.Penny(host, None)

    assert (
        await plugin._cmd_colors(["save"]) == "Colors: no live colour changes to save."
    )

    await plugin._cmd_colors(["4", "#FF00AA"])
    message = await plugin._cmd_colors(["save"])
    assert "saved 1 slot override(s) for penny" in message
    assert json.loads(path.read_text(encoding="utf-8")) == {"penny": {"4": "#FF00AA"}}

    await plugin._cmd_colors(["thinking", "#123456"])
    message = await plugin._cmd_colors(["save"])
    assert "saved 2 slot override(s) for penny" in message
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "penny": {"4": "#FF00AA", "6": "#123456"}
    }

    message = await plugin._cmd_colors(["unsave", "4"])
    assert "removed saved override for slot 4" in message
    assert json.loads(path.read_text(encoding="utf-8")) == {"penny": {"6": "#123456"}}

    message = await plugin._cmd_colors(["unsave"])
    assert "removed all saved overrides" in message
    assert json.loads(path.read_text(encoding="utf-8")) == {}
    assert "no saved overrides" in await plugin._cmd_colors(["unsave"])


def test_color_picker_state_math_and_hex_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)

    state = penny._ColorPickerState.from_hex("#22D3EE")
    assert (state.red, state.green, state.blue) == (34, 211, 238)
    assert state.hex == "#22D3EE"
    assert state.adjust("r", 1)
    assert state.red == 42
    assert state.adjust("nope", 1) is False
    assert penny._rgb_to_hsv(255, 0, 0) == (0, 100, 100)
    assert penny._hsv_to_rgb(240, 100, 100) == (0, 0, 255)
    rows = {value: label for label, value in penny._picker_rows(state)}
    assert rows["r"].startswith("R ")
    assert "█" in penny._slider(255, 255)
    for digit in "abcdef":
        assert state.type_hex_digit(digit)
    assert state.hex == "#ABCDEF"
    assert state.backspace_hex()
    assert state.hex_buffer == "ABCDE"
    preview = penny._color_preview("#22D3EE")
    assert "#22D3EE" in preview
    assert "rgb(34, 211, 238)" in preview


def test_pick_args_and_external_colour_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)

    parse = penny._parse_pick_args
    assert parse([]) == (None, False, None)
    assert parse(["4", "--save"]) == ("4", True, None)
    assert parse(["--picker", "termpicker", "INFO"]) == ("INFO", False, "termpicker")
    assert parse(["--picker=rgb-tui"]) == (None, False, "rgb-tui")
    assert parse(["--bad"]) is None
    assert penny._parse_external_color("#aabbcc\n") == "#AABBCC"
    assert penny._parse_external_color("rgb(1, 2, 3)") == "#010203"
    assert penny._parse_external_color("nothing") is None
    assert "pick" in penny.Penny._complete_colors(None, [])
    assert "--picker" in penny.Penny._complete_colors(None, ["pick"])

    monkeypatch.setattr(penny.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert penny._external_picker_command("termpicker") == [
        "/usr/bin/termpicker",
        "--oneshot",
    ]
    assert penny._external_picker_command("rgb-tui") == ["/usr/bin/rgb-tui"]
    monkeypatch.setattr(penny.shutil, "which", lambda name: None)
    assert penny._external_picker_command("termpicker") is None


async def test_colors_pick_builtin_applies_and_saves(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    penny = _load_penny(monkeypatch)
    _interactive_env(monkeypatch, penny)
    palette, _applied = _install_colors_theme(monkeypatch)
    path = tmp_path / "penny-colors.json"
    monkeypatch.setattr(penny, "_COLOR_OVERRIDES_PATH", path)
    host = _host(terminal=True)
    host.console.file = io.StringIO()
    plugin = penny.Penny(host, None)
    built: list[tuple[str, str]] = []

    def fake_build(current_hex: str, *, title: str) -> object:
        built.append((current_hex, title))
        return object()

    monkeypatch.setattr(penny, "_build_color_picker_menu", fake_build)

    async def fake_run(builder: object) -> object:
        return types.SimpleNamespace(
            cancelled=False, item=types.SimpleNamespace(value="#FF00AA")
        )

    monkeypatch.setattr(penny, "_run_picker_menu", fake_run)

    message = await plugin._cmd_colors(["pick", "4", "--save"])

    assert "slot 4 (AI_CYAN/INFO)" in message
    assert "#FF00AA" in message
    assert palette.ansi[4] == "#FF00AA"
    assert built == [("#22D3EE", "Colour picker · slot 4 (AI_CYAN/INFO)")]
    assert json.loads(path.read_text(encoding="utf-8")) == {"penny": {"4": "#FF00AA"}}


async def test_colors_pick_without_selector_chooses_slot_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    _interactive_env(monkeypatch, penny)
    palette, _applied = _install_colors_theme(monkeypatch)
    host = _host(terminal=True)
    host.console.file = io.StringIO()
    plugin = penny.Penny(host, None)
    built: list[str] = []
    results = [
        types.SimpleNamespace(cancelled=False, item=types.SimpleNamespace(value=6)),
        types.SimpleNamespace(
            cancelled=False, item=types.SimpleNamespace(value="#112233")
        ),
    ]

    monkeypatch.setattr(
        penny,
        "_build_slot_picker_menu",
        lambda slots, meta: ("slots", slots, meta),
    )

    def fake_build(current_hex: str, *, title: str) -> object:
        built.append(current_hex)
        return object()

    monkeypatch.setattr(penny, "_build_color_picker_menu", fake_build)

    async def fake_run(builder: object) -> object:
        return results.pop(0)

    monkeypatch.setattr(penny, "_run_picker_menu", fake_run)

    await plugin._cmd_colors(["pick"])

    assert built == ["#9B77FF"]
    assert palette.ansi[6] == "#112233"


async def test_colors_pick_external_bridge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    _interactive_env(monkeypatch, penny)
    palette, _applied = _install_colors_theme(monkeypatch)
    host = _host(terminal=True)
    host.console.file = io.StringIO()
    plugin = penny.Penny(host, None)
    requested: list[str] = []

    def fake_command(tool: str) -> list[str]:
        requested.append(tool)
        return ["/usr/bin/termpicker", "--oneshot"]

    monkeypatch.setattr(penny, "_external_picker_command", fake_command)

    async def fake_external(command: list[str]) -> str:
        assert command == ["/usr/bin/termpicker", "--oneshot"]
        return "#ABCDEF"

    monkeypatch.setattr(penny, "_run_external_picker", fake_external)

    message = await plugin._cmd_colors(["pick", "INFO", "--picker", "termpicker"])

    assert requested == ["termpicker"]
    assert "#ABCDEF" in message
    assert palette.ansi[4] == "#ABCDEF"

    monkeypatch.setattr(penny, "_external_picker_command", lambda tool: None)
    message = await plugin._cmd_colors(["pick", "4", "--external"])
    assert "external picker not found" in message


async def test_colors_pick_cancel_and_terminal_requirement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    penny = _load_penny(monkeypatch)
    _interactive_env(monkeypatch, penny)
    _install_colors_theme(monkeypatch)

    async def cancelled(builder: object) -> object:
        return types.SimpleNamespace(cancelled=True, item=None)

    host = _host(terminal=True)
    plugin = penny.Penny(host, None)
    monkeypatch.setattr(penny, "_build_color_picker_menu", lambda hexv, *, title: 1)
    monkeypatch.setattr(penny, "_run_picker_menu", cancelled)
    assert await plugin._cmd_colors(["pick", "4"]) == "Colors: picker cancelled."

    plain = penny.Penny(_host(terminal=False), None)
    assert "needs a terminal" in await plain._cmd_colors(["pick", "4"])
