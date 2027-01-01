"""Tests for the iTerm2 helper's status-bar and peek helper functions."""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import types

import pytest

pytestmark = pytest.mark.unit

_HELPER = (
    Path(__file__).resolve().parents[3]
    / ".pax"
    / "home-assets"
    / "pax"
    / "iterm2"
    / "helper.py"
)

_HUD_BACKGROUND = {
    "Red Component": 0.0,
    "Green Component": 0.0,
    "Blue Component": 0.0,
    "Alpha Component": 1.0,
    "Color Space": "P3",
}


def _plain(text: str) -> str:
    """Drop the status bar's HTML colour tags, leaving the measured text."""
    return re.sub(r"<[^>]+>", "", text)


def _status_bar_layout(
    registration: bytes, font: str = ".AppleSystemUIFont 12"
) -> dict[str, object]:
    return {
        "advanced configuration": {
            "font": font,
            "background color": dict(_HUD_BACKGROUND),
        },
        "components": [
            {
                "class": "iTermStatusBarRPCProvidedTextComponent",
                "configuration": {
                    "knobs": {"shared font": ""},
                    "layout advanced configuration dictionary value": {"font": font},
                    "registration request v2": base64.b64encode(registration).decode(),
                },
            }
        ],
    }


def _load_helper(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Import helper.py without requiring the ``iterm2`` package."""
    fake = types.ModuleType("iterm2")
    fake.Reference = lambda name: name  # ty: ignore[missing-attribute]
    fake.Connection = type("Connection", (), {})  # ty: ignore[missing-attribute]

    class FakeComponent:
        class Format:
            HTML = "html"

        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs
            self.rpc: object | None = None
            self.onclick: object | None = None
            self.unread: list[tuple[str, int]] = []
            self.popover: tuple[object, ...] | None = None

        async def async_register(self, connection, rpc, onclick=None):
            self.rpc = rpc
            self.onclick = onclick

        async def async_set_unread_count(self, session_id, count):
            self.unread.append((session_id, count))

        async def async_open_popover(self, session_id, html, size):
            self.popover = (session_id, html, size)

    fake.StatusBarComponent = FakeComponent  # ty: ignore[missing-attribute]
    fake.StringKnob = lambda **kwargs: kwargs  # ty: ignore[missing-attribute]
    fake.Size = lambda width, height: (width, height)  # ty: ignore[missing-attribute]
    fake.StatusBarRPC = lambda func: func  # ty: ignore[missing-attribute]

    async def empty_app(connection):  # ty: ignore[missing-attribute]
        return types.SimpleNamespace(windows=())

    fake.async_get_app = empty_app  # ty: ignore[missing-attribute]
    monkeypatch.setitem(sys.modules, "iterm2", fake)
    spec = importlib.util.spec_from_file_location("pax_iterm2_helper_test", _HELPER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.req(["REQ-ITERM2HUD-008"])
def test_hud_variants_longest_first(monkeypatch: pytest.MonkeyPatch) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setattr(helper.time, "time", lambda: 1000.0)
    variants = helper.hud_variants(
        "working",
        "openai:gpt-6.2-sol",
        "main",
        "mahavishnu",
        "Conversation",
        "2/5",
        "988",
    )
    assert variants == [
        "Penny Pax | 12s | gpt-6.2-sol | main | plan 2/5",
        "Penny Pax | 12s | gpt-6.2-sol | main",
        "Penny Pax | 12s | gpt-6.2-sol",
        "Penny Pax | 12s",
    ]


@pytest.mark.req(["REQ-ITERM2HUD-008"])
def test_hud_empty_state_is_blank(monkeypatch: pytest.MonkeyPatch) -> None:
    helper = _load_helper(monkeypatch)
    assert helper.hud_variants("", "model", "main", "dir", "title", "1/2", "988") == ""


@pytest.mark.req(["REQ-ITERM2HUD-002", "REQ-ITERM2HUD-008"])
def test_hud_idle_omits_elapsed(monkeypatch: pytest.MonkeyPatch) -> None:
    helper = _load_helper(monkeypatch)
    assert helper.hud_variants("idle", "", "", "", "", "", "") == ["Penny Pax"]


@pytest.mark.req(["REQ-ITERM2HUD-002"])
def test_fmt_elapsed_boundaries(monkeypatch: pytest.MonkeyPatch) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setattr(helper.time, "time", lambda: 10000.0)
    assert helper._fmt_elapsed("9999") == "1s"
    assert helper._fmt_elapsed("9940") == "1m00"
    assert helper._fmt_elapsed("6400") == "1h00"
    assert helper._fmt_elapsed("") == ""
    assert helper._fmt_elapsed("not-a-timestamp") == ""


@pytest.mark.req(["REQ-ITERM2HUD-008"])
def test_popover_html_escapes_values(monkeypatch: pytest.MonkeyPatch) -> None:
    helper = _load_helper(monkeypatch)
    html = helper._popover_html(
        {
            "pax_state": "working",
            "pax_model": "<script>",
            "pax_branch": "main",
            "pax_started": "988",
        },
        state="working",
    )
    assert "&lt;script&gt;" in html
    assert "<b>Model:</b>" in html
    assert "<b>State:</b> working" in html


@pytest.mark.req(["REQ-ITERM2HUD-002"])
async def test_dispatch_banner_reports_welcome_panel_presence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))

    class Line:
        def __init__(self, text: str) -> None:
            self.text = text

        def string(self) -> str:
            return self.text

    class Screen:
        def __init__(self, lines: list[str]) -> None:
            self.lines = [Line(text) for text in lines]
            self.number_of_lines = len(self.lines)

        def line(self, index: int) -> Line:
            return self.lines[index]

    class Session:
        def __init__(self, screen: Screen) -> None:
            self.screen = screen

        async def async_get_screen_contents(self) -> Screen:
            return self.screen

    banner = Screen(
        [
            "Penny Pax",
            "/fleet for ecosystem health · /tasks for local agents",
        ]
    )
    session = Session(banner)

    class App:
        def get_session_by_id(self, guid: str) -> Session | None:
            return session if guid == "abc" else None

    async def fake_get_app(connection: object) -> App:
        return App()

    monkeypatch.setattr(helper.iterm2, "async_get_app", fake_get_app)
    monkeypatch.setattr(helper, "_connection", object())
    assert await helper._dispatch({"action": "banner", "session": "w0t0p0:abc"}) == {
        "ok": True,
        "present": True,
    }
    banner.number_of_lines = 1
    assert await helper._dispatch({"action": "banner", "session": "w0t0p0:abc"}) == {
        "ok": True,
        "present": False,
    }
    assert await helper._dispatch(
        {"action": "banner", "session": "w0t0p0:missing"}
    ) == {"ok": True, "present": None}


@pytest.mark.req(["REQ-ITERM2HUD-009"])
def test_config_dir_honours_override(monkeypatch: pytest.MonkeyPatch) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", "/tmp/pax-iterm2-test")
    assert helper.config_dir() == Path("/tmp/pax-iterm2-test")
    assert helper.socket_path() == Path("/tmp/pax-iterm2-test/helper.sock")


@pytest.mark.req(["REQ-ITERM2HUD-001"])
def test_resolve_fields_legacy_none_and_knob(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    assert helper._resolve_fields(None, "") is None
    assert helper._resolve_fields("none", "") == []
    assert helper._resolve_fields("40,bogus,10", "") == ["10", "40"]
    assert helper._resolve_fields("10,11", "62,40") == ["40", "62"]
    assert helper._resolve_fields("10,11", "bogus") == ["10", "11"]


@pytest.mark.req(
    ["REQ-ITERM2HUD-002", "REQ-ITERM2HUD-005", "REQ-ITERM2HUD-006", "REQ-ITERM2HUD-007"]
)
def test_compose_hud_selected_and_attention_rules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    variants = helper.compose_hud(
        {
            "pax_state": "working",
            "pax_started": "988",
            "pax_tool": "shell",
            "pax_tool_started": "999",
            "pax_git": "main*↑2↓1",
        },
        fields=["14", "20", "40"],
        now=1000.0,
    )
    assert _plain(variants[0]) == (
        "     Penny Pax       |   elapsed: 12s   |    main: *↑2↓1     |       shell: 1s"
    )
    assert '<font color="#22D3EE">shell</font>' in variants[0]
    assert '<font color="#2CF54A">↑2</font>' in variants[0]
    assert '<font color="#FF2424">↓1</font>' in variants[0]
    assert _plain(variants[1]) == (
        "     Penny Pax       |   elapsed: 12s   |       shell: 1s"
    )
    blocked = helper.compose_hud(
        {
            "pax_state": "approval",
            "pax_blocked": "approval: shell",
            "pax_blocked_since": "980",
            "pax_blocked_count": "1 approval",
            "pax_started": "900",
        },
        fields=["10", "11", "13", "14"],
        now=1000.0,
    )
    assert _plain(blocked[0]) == (
        "     Penny Pax       |   approval: shell    | waiting 20s  |   1 approval"
    )
    assert "12s" not in _plain(blocked[0])
    waiting = helper.compose_hud(
        {"pax_state": "approval", "pax_blocked": "approval: shell"},
        fields=["13"],
        now=1000.0,
    )
    assert [_plain(row) for row in waiting] == ["     Penny Pax"]


@pytest.mark.req(["REQ-ITERM2HUD-003", "REQ-ITERM2HUD-008"])
def test_sanitize_and_pid_liveness(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    assert helper._sanitize("  a\x1b[31m\nb  ", 40) == "a[31m b"
    assert helper._pid_alive("") is True
    assert helper._pid_alive("not-a-pid") is True
    assert helper._pid_alive(str(helper.os.getpid())) is True
    assert helper._pid_alive(str(999_999_999)) is False


@pytest.mark.req(["REQ-ITERM2HUD-003", "REQ-ITERM2HUD-008"])
def test_popover_html_escapes_attention(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    html = helper._popover_html(
        {"pax_state": "idle", "pax_branch": "main"},
        state="idle",
        attention=[
            {"session_id": "1", "name": "<tab&>", "state": "approval", "age": "2m00"}
        ],
    )
    assert "&lt;tab&amp;&gt;" in html
    assert "<tab&>" not in html
    assert "approval" in html


@pytest.mark.req(
    [
        "REQ-ITERM2HUD-002",
        "REQ-ITERM2HUD-005",
        "REQ-ITERM2HUD-006",
        "REQ-ITERM2HUD-007",
        "REQ-ITERM2HUD-008",
    ]
)
def test_compose_hud_full_fields_and_width_variants(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    fields = [
        "10",
        "11",
        "12",
        "13",
        "14",
        "16",
        "20",
        "31",
        "32",
        "40",
        "62",
        "63",
        "64",
        "70",
    ]
    variants = helper.compose_hud(
        {
            "pax_state": "working",
            "pax_state_since": "990",
            "pax_started": "990",
            "pax_tool": "shell",
            "pax_tool_started": "995",
            "pax_tool_count": "2",
            "pax_tool_errors": "1",
            "pax_plan": "2/3",
            "pax_plan_blocked": "1",
            "pax_tasks_count": "1",
            "pax_tasks_label": "Explore",
            "pax_tasks_started": "995",
            "pax_git": "main*↑2↓1",
            "pax_fleet": "fleet 6/6",
            "pax_pool": "pool 3 workers",
            "pax_mcp": "tools: 5/5",
            "pax_size": "182×53",
        },
        fields=fields,
        now=1000.0,
        attention_count=2,
    )
    assert _plain(variants[0]) == (
        "     Penny Pax       |   elapsed: 10s   |  2 pax need input  |  "
        "tasks: 2/3 (1 blocked)  |  1 task (Explore 5s)   |    main: *↑2↓1     "
        "| pool: 3 workers  | fleet: 6/6  |      tools: 5/5      |      182×53      "
        "|       shell: 5s"
    )
    assert '<font color="#2CF54A">6/6</font>' in variants[0]
    assert '<font color="#2CF54A">3 workers</font>' in variants[0]
    assert '<font color="#2CF54A">5/5</font>' in variants[0]
    assert len(variants) == 4
    assert "need input" not in _plain(variants[1])
    assert "main*↑2↓1" not in _plain(variants[2])
    assert "shell: 5s" in _plain(variants[2])
    assert _plain(variants[-1]) == "     Penny Pax       |   elapsed: 10s"


@pytest.mark.req(["REQ-ITERM2HUD-008"])
def test_compose_hud_fields_have_stable_widths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    short = helper.compose_hud(
        {
            "pax_state": "working",
            "pax_started": "990",
            "pax_tool": "sh",
            "pax_tool_started": "995",
            "pax_git": "main",
            "pax_fleet": "fleet 6/6",
        },
        fields=["14", "20", "40", "62"],
        now=1000.0,
    )[0]
    long = helper.compose_hud(
        {
            "pax_state": "working",
            "pax_started": "990",
            "pax_tool": "update_task_status",
            "pax_tool_started": "995",
            "pax_git": "feature/very-long-branch",
            "pax_fleet": "fleet 6/6",
        },
        fields=["14", "20", "40", "62"],
        now=1000.0,
    )[0]
    short_parts = _plain(short).split(" | ")
    long_parts = _plain(long).split(" | ")
    assert len(short_parts) == 5
    # The last field drops its trailing padding in the unscaled variants; the columns before it stay fixed.
    assert [len(part) for part in short_parts[:4]] == [
        len(part) for part in long_parts[:4]
    ]
    assert helper._fit_field("12s", 5) == " 12s "
    assert helper._fit_field("12", 5) == " 12  "
    assert helper._fit_field("1234567", 5) == "12345"
    assert helper._hud_column_widths([4, 3, 2], [20, 14, 11], 45) == [20, 14, 11]
    assert helper._hud_column_widths([30, 1], [20, 14], 34) == [30, 4]


@pytest.mark.req(["REQ-ITERM2HUD-008"])
def test_fields_json_declares_fallback_widths(monkeypatch: pytest.MonkeyPatch) -> None:
    helper = _load_helper(monkeypatch)
    data = json.loads((_HELPER.parent / "fields.json").read_text(encoding="utf-8"))
    widths = {field["code"]: field["width"] for field in data["fields"]}
    assert widths == helper.FALLBACK_WIDTHS


@pytest.mark.req(["REQ-ITERM2HUD-008"])
def test_updated_hud_layout_bumps_pax_font_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    helper = _load_helper(monkeypatch)
    pax_layout = _status_bar_layout(b"pax_hud")
    updated = helper._updated_hud_layout(pax_layout)
    assert updated is not None
    assert updated["advanced configuration"]["font"] == "Menlo-Regular 13"
    assert updated["advanced configuration"]["background color"] == (
        helper.HUD_BACKGROUND_COLOR
    )
    missing_background = _status_bar_layout(b"pax_hud", "Menlo-Regular 13")
    del missing_background["advanced configuration"]["background color"]  # type: ignore[attr-defined]
    fixed = helper._updated_hud_layout(missing_background)
    assert fixed is not None
    assert fixed["advanced configuration"]["background color"] == (
        helper.HUD_BACKGROUND_COLOR
    )
    component = updated["components"][0]["configuration"]
    assert component["layout advanced configuration dictionary value"]["font"] == (
        "Menlo-Regular 13"
    )
    assert component["knobs"]["shared font"] == ""
    assert pax_layout["advanced configuration"]["font"] == ".AppleSystemUIFont 12"
    assert (
        helper._updated_hud_layout(_status_bar_layout(b"pax_hud", "Menlo-Regular 15"))
        is None
    )
    assert helper._updated_hud_layout(_status_bar_layout(b"other_hud")) is None
    coloured = _status_bar_layout(b"pax_hud", "Menlo-Regular 15")
    knobs = coloured["components"][0]["configuration"]["knobs"]  # type: ignore[index]
    knobs["shared text color"] = {
        "Red Component": 0.8,
        "Green Component": 0.8,
        "Blue Component": 0.8,
    }
    recoloured = helper._updated_hud_layout(coloured)
    assert recoloured is not None
    assert (
        recoloured["components"][0]["configuration"]["knobs"]["shared text color"]  # type: ignore[index]
        == helper.HUD_TEXT_COLOR
    )
    assert helper._updated_hud_layout(recoloured) is None


@pytest.mark.req(["REQ-ITERM2HUD-008"])
async def test_apply_status_bar_font_updates_only_pax_profiles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    helper = _load_helper(monkeypatch)

    class FakeProfile:
        def __init__(self, layout: dict[str, object]) -> None:
            self.all_properties = {"Status Bar Layout": layout}
            self.sets: list[tuple[str, object]] = []

        async def _async_simple_set(self, key: str, value: object) -> None:
            self.sets.append((key, value))

    pax = FakeProfile(_status_bar_layout(b"pax_hud"))
    other = FakeProfile(_status_bar_layout(b"other_hud"))

    class FakeProfileAPI:
        @staticmethod
        async def async_get(connection: object) -> list[FakeProfile]:
            return [pax, other]

    monkeypatch.setattr(helper.iterm2, "Profile", FakeProfileAPI, raising=False)
    assert await helper._apply_status_bar_font(object()) is True
    assert len(pax.sets) == 1
    assert pax.sets[0][0] == "Status Bar Layout"
    assert pax.sets[0][1]["advanced configuration"]["font"] == "Menlo-Regular 13"
    assert other.sets == []


@pytest.mark.req(["REQ-ITERM2HUD-003", "REQ-ITERM2HUD-008"])
async def test_status_bar_rpc_excludes_current_session_from_attention(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    monkeypatch.setattr(
        helper,
        "_attention_cache",
        [
            {"session_id": "other", "name": "Other", "state": "question", "age": "2s"},
            {"session_id": "third", "name": "Third", "state": "approval", "age": "1s"},
        ],
    )
    component = await helper._register_status_bar(object())
    assert component.kwargs["identifier"] == "com.bodai.penny-pax.hud"
    assert component.kwargs["knobs"][0]["key"] == "fields"
    rpc = component.rpc
    assert rpc is not None
    own = await rpc(
        {"fields": ""},
        state="working",
        callsign="",
        hud_fields="16",
        _session_id="self",
    )
    other = await rpc(
        {"fields": ""},
        state="working",
        callsign="",
        hud_fields="16",
        _session_id="other",
    )
    assert _plain(own[0]) == "     Penny Pax       |  2 pax need input"
    assert _plain(other[0]) == "     Penny Pax       | 1 pax needs input"


@pytest.mark.req(["REQ-ITERM2HUD-008"])
async def test_status_bar_rpc_returns_width_adaptive_variants(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A narrower frame than the full HUD needs a fitting fallback variant."""
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    component = await helper._register_status_bar(object())
    rpc = component.rpc
    assert rpc is not None
    variants = await rpc(
        {"fields": ""},
        state="idle",
        hud_fields="20,40",
        _session_id="self",
        session_columns="160",
        session_rows="51",
    )
    assert isinstance(variants, list)
    assert len(variants) > 1
    lengths = [len(re.sub(r"<[^>]+>", "", variant)) for variant in variants]
    assert lengths[0] == 158
    assert lengths == sorted(lengths, reverse=True)
    assert len(set(lengths)) == len(lengths)
    helper._session_cell_widths["self"] = 1464.0 / 160
    filled = await rpc(
        {"fields": ""},
        state="idle",
        hud_fields="20,40",
        _session_id="self",
        session_columns="160",
        session_rows="51",
    )
    assert len(re.sub(r"<[^>]+>", "", filled[0])) == 183


def test_hud_width_columns_fills_status_bar_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    helper = _load_helper(monkeypatch)
    assert helper.hud_width_columns(160, 1464.0 / 160) == 183
    assert helper.hud_width_columns(160, 0.0) == 158
    assert helper.hud_width_columns(0, 9.15) is None


@pytest.mark.req(["REQ-ITERM2HUD-002", "REQ-ITERM2HUD-008"])
def test_compose_hud_callsign_replaces_baseline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    working = helper.compose_hud(
        {
            "pax_state": "working",
            "pax_callsign": "Aster Lane",
            "pax_started": "990",
            "pax_tool": "shell",
            "pax_tool_started": "995",
            "pax_git": "main*↑2↓1",
        },
        fields=["14", "20", "40"],
        now=1000.0,
    )
    assert _plain(working[0]) == (
        "     Aster Lane      |   elapsed: 10s   |    main: *↑2↓1     |       shell: 5s"
    )
    assert working[0].startswith('<font color="#9A9086">     Aster Lane')
    blocked = helper.compose_hud(
        {
            "pax_state": "approval",
            "pax_callsign": "Aster Lane",
            "pax_blocked": "approval: shell",
            "pax_blocked_since": "980",
            "pax_blocked_count": "1 approval",
        },
        fields=["10", "11", "13", "14"],
        now=1000.0,
    )
    assert _plain(blocked[0]) == (
        "     Aster Lane      |   approval: shell    | waiting 20s  |   1 approval"
    )


@pytest.mark.req(["REQ-ITERM2HUD-002", "REQ-ITERM2HUD-003"])
async def test_poll_once_aggregates_live_attention_and_unread(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    live_pid = str(os.getpid())

    class FakeSession:
        def __init__(self, sid: str, name: str, values: dict[str, str]) -> None:
            self.session_id = sid
            self.name = name
            self._values = values

        async def async_get_variable(self, key: str) -> str | None:
            return self._values.get(key)

    sessions = [
        FakeSession(
            "s1",
            "Main",
            {
                "user.pax_state": "approval",
                "user.pax_pid": live_pid,
                "user.pax_blocked_since": "980",
                "user.pax_hud_fields": "12,16",
                "user.pax_unread": "3",
            },
        ),
        FakeSession(
            "s2",
            "Work",
            {
                "user.pax_state": "working",
                "user.pax_pid": live_pid,
                "user.pax_hud_fields": "12",
                "user.pax_unread": "2",
            },
        ),
        FakeSession(
            "s3",
            "Dead",
            {
                "user.pax_state": "question",
                "user.pax_pid": "999999999",
                "user.pax_blocked_since": "970",
                "user.pax_hud_fields": "12",
                "user.pax_unread": "1",
            },
        ),
    ]
    app = types.SimpleNamespace(
        windows=[
            types.SimpleNamespace(
                tabs=[types.SimpleNamespace(sessions=sessions, floating_sessions=())]
            )
        ]
    )

    async def fake_get_app(connection):
        return app

    monkeypatch.setattr(helper.iterm2, "async_get_app", fake_get_app)

    class FakeComponent:
        def __init__(self) -> None:
            self.unread: list[tuple[str, int]] = []

        async def async_set_unread_count(self, session_id: str, count: int) -> None:
            self.unread.append((session_id, count))

    component = FakeComponent()
    monkeypatch.setattr(helper, "_component", component)
    await helper._poll_once(object(), now=1000.0)
    assert helper._attention_cache == [
        {
            "session_id": "s1",
            "name": "Main",
            "state": "approval",
            "age": "20s",
        }
    ]
    assert sorted(component.unread) == [("s1", 3), ("s2", 2), ("s3", 1)]


@pytest.mark.req(["REQ-ITERM2HUD-009"])
async def test_helper_lifecycle_ping_and_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    helper = _load_helper(monkeypatch)
    with tempfile.TemporaryDirectory(prefix="paxh-", dir="/tmp") as short_dir:
        monkeypatch.setenv("PENNY_ITERM2_DIR", short_dir)
        await helper._serve_connection(object())
        path = Path(short_dir) / "helper.sock"
        assert path.exists()
        reader, writer = await asyncio.open_unix_connection(str(path))
        writer.write(b'{"action":"ping"}\n')
        await writer.drain()
        payload = await asyncio.wait_for(reader.readline(), timeout=2)
        ping = json.loads(payload)
        assert ping["ok"] is True
        assert ping["message"] == "pong"
        assert ping["source_mtime"] == helper._SOURCE_MTIME
        writer.close()
        await writer.wait_closed()
        poller = helper._poller_task
        assert poller is not None
        helper._shutdown()
        helper._remove_socket()
        assert not path.exists()
        try:
            await poller
        except asyncio.CancelledError:
            pass
        assert poller.done()
        assert helper._server is None
        assert helper._poller_task is None
        assert helper._connection is None
        assert helper._component is None
        assert helper._attention_cache == []


@pytest.mark.req(["REQ-ITERM2HUD-009"])
def test_main_teardown_and_reconnect(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    calls: list[tuple[object, str, object]] = []

    class FakeConnection:
        def run(self, retry: object, coro: object, debug: object) -> None:
            calls.append((retry, getattr(coro, "__name__", ""), debug))
            if len(calls) == 1:
                raise RuntimeError("connection dropped")
            raise SystemExit(0)

    monkeypatch.setattr(helper.iterm2, "Connection", FakeConnection)
    monkeypatch.setattr(helper, "_acquire_lock", lambda: None)
    monkeypatch.setattr(helper.time, "sleep", lambda _seconds: None)
    stale = tmp_path / "helper.sock"
    stale.write_text("stale")
    with pytest.raises(SystemExit) as exc:
        helper.main()
    assert exc.value.code == 0
    assert len(calls) == 2
    assert calls[0] == (True, "_serve_connection", False)
    assert not stale.exists()
    assert helper._server is None
    assert helper._poller_task is None
    assert helper._connection is None
    assert helper._component is None


@pytest.mark.req(["REQ-ITERM2HUD-009"])
def test_single_instance_lock_in_temp_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    helper._acquire_lock()
    try:
        assert (tmp_path / "helper.lock").exists()
        with pytest.raises(SystemExit) as exc:
            helper._acquire_lock()
        assert exc.value.code == 0
    finally:
        fd = getattr(helper, "_lock_fd", None)
        if fd is not None:
            os.close(fd)
            helper._lock_fd = None


@pytest.mark.req(["REQ-ITERM2HUD-008"])
def test_compose_hud_expands_to_width_and_keeps_git_paren(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    rendered = helper.compose_hud(
        {
            "pax_state": "idle",
            "pax_state_since": "940",
            "pax_git": "main \u219129 (rebasing)",
            "pax_fleet": "fleet 6/6",
            "pax_pool": "pool healthy",
            "pax_mcp": "mcp 0/828 tools",
            "pax_size": "182×53",
        },
        fields=["14", "20", "40", "62", "63", "64", "70"],
        now=1000.0,
        width=180,
    )
    text = _plain(rendered[0])
    assert len(text) == 180
    assert " | " in text
    assert " · " not in text
    assert "main: \u219129 (rebasing)" in text
    assert "tools: 0/828" in text
    assert "pax: idle" in text
    assert "Penny Pax" in text


@pytest.mark.req(["REQ-ITERM2HUD-002", "REQ-ITERM2HUD-008"])
def test_compose_hud_tool_field_falls_back_to_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    for state, label in (
        ("working", "pax: working"),
        ("idle", "pax: idle"),
        ("done", "pax: done"),
    ):
        rendered = helper.compose_hud(
            {"pax_state": state, "pax_state_since": "990"},
            fields=["20"],
            now=1000.0,
        )
        assert label in _plain(rendered[0])
        assert " · " not in _plain(rendered[0])
        assert '<font color="#22D3EE">' not in rendered[0]
    with_tool = helper.compose_hud(
        {
            "pax_state": "working",
            "pax_tool": "run_code",
            "pax_tool_started": "949",
        },
        fields=["20"],
        now=1000.0,
    )
    assert "run_code: 51s" in _plain(with_tool[0])
    assert '<font color="#22D3EE">run_code</font>' in with_tool[0]


@pytest.mark.req(["REQ-ITERM2HUD-008"])
def test_compose_hud_keeps_fixed_field_fractions_as_values_change(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    values = {
        "pax_state": "working",
        "pax_started": "940",
        "pax_git": "main \u219129 (rebasing)",
        "pax_fleet": "fleet 6/6",
        "pax_size": "182×53",
    }
    with_tool = helper.compose_hud(
        {**values, "pax_tool": "run_code", "pax_tool_started": "949"},
        fields=["14", "20", "40", "62", "70"],
        now=1000.0,
        width=180,
    )[0]
    with_short_tool = helper.compose_hud(
        {**values, "pax_tool": "sh", "pax_tool_started": "999"},
        fields=["14", "20", "40", "62", "70"],
        now=1000.0,
        width=180,
    )[0]
    no_tool = helper.compose_hud(
        values,
        fields=["14", "20", "40", "62", "70"],
        now=1000.0,
        width=180,
    )[0]
    with_tool = _plain(with_tool)
    with_short_tool = _plain(with_short_tool)
    no_tool = _plain(no_tool)
    assert len(with_tool) == len(with_short_tool) == len(no_tool) == 180
    assert with_tool.count(" | ") == with_short_tool.count(" | ") == 5
    assert [i for i in range(len(with_tool)) if with_tool.startswith(" | ", i)] == [
        i for i in range(len(no_tool)) if no_tool.startswith(" | ", i)
    ]
    assert "main: \u219129 (rebasing)" in no_tool
    assert "pax: working" in no_tool


@pytest.mark.req(["REQ-ITERM2HUD-008"])
def test_compose_hud_matches_footer_palette_and_muted_chrome(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", str(tmp_path))
    assert helper.HUD_OK_COLOR == "#2CF54A"
    assert helper.HUD_WARN_COLOR == "#D9C152"
    assert helper.HUD_ERROR_COLOR == "#FF2424"
    assert helper.HUD_TOOL_COLOR == "#22D3EE"
    assert helper.HUD_MUTED_COLOR == "#9A9086"
    rendered = helper.compose_hud(
        {
            "pax_state": "working",
            "pax_state_since": "990",
            "pax_tool": "shell",
            "pax_tool_started": "995",
            "pax_git": "↑2↓1 (rebasing)",
            "pax_fleet": "fleet 6/6",
            "pax_pool": "pool degraded",
        },
        fields=["20", "40", "62", "63"],
        now=1000.0,
    )[0]
    assert '<font color="#9A9086"> | </font>' in rendered
    assert '<font color="#22D3EE">shell</font>' in rendered
    assert '<font color="#2CF54A">↑2</font>' in rendered
    assert '<font color="#FF2424">↓1</font>' in rendered
    assert '<font color="#D9C152">(rebasing)</font>' in rendered
    assert '<font color="#2CF54A">6/6</font>' in rendered
    assert '<font color="#D9C152">degraded</font>' in rendered
