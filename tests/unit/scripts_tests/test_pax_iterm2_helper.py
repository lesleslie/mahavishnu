"""Tests for the iTerm2 helper's status-bar and peek helper functions."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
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


def _load_helper(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Import helper.py without requiring the ``iterm2`` package."""
    fake = types.ModuleType("iterm2")
    fake.Reference = lambda name: f"ref:{name}"  # type: ignore[attr-defined]
    fake.Connection = type("Connection", (), {})  # type: ignore[attr-defined]
    fake.StatusBarComponent = type("StatusBarComponent", (), {})  # type: ignore[attr-defined]
    fake.Size = tuple  # type: ignore[attr-defined]
    fake.StatusBarRPC = lambda func: func  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "iterm2", fake)
    spec = importlib.util.spec_from_file_location("pax_iterm2_helper_test", _HELPER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
        "pax working · 12s · gpt-6.2-sol · main · plan 2/5",
        "pax working · 12s · gpt-6.2-sol · main",
        "pax working · 12s · gpt-6.2-sol",
        "pax working · 12s",
    ]


def test_hud_empty_state_is_blank(monkeypatch: pytest.MonkeyPatch) -> None:
    helper = _load_helper(monkeypatch)
    assert helper.hud_variants("", "model", "main", "dir", "title", "1/2", "988") == ""


def test_hud_idle_omits_elapsed(monkeypatch: pytest.MonkeyPatch) -> None:
    helper = _load_helper(monkeypatch)
    assert helper.hud_variants("idle", "", "", "", "", "", "") == ["pax idle"]


def test_fmt_elapsed_boundaries(monkeypatch: pytest.MonkeyPatch) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setattr(helper.time, "time", lambda: 10000.0)
    assert helper._fmt_elapsed("9999") == "1s"
    assert helper._fmt_elapsed("9940") == "1m00"
    assert helper._fmt_elapsed("6400") == "1h00"
    assert helper._fmt_elapsed("") == ""
    assert helper._fmt_elapsed("not-a-timestamp") == ""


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


def test_config_dir_honours_override(monkeypatch: pytest.MonkeyPatch) -> None:
    helper = _load_helper(monkeypatch)
    monkeypatch.setenv("PENNY_ITERM2_DIR", "/tmp/pax-iterm2-test")
    assert helper.config_dir() == Path("/tmp/pax-iterm2-test")
    assert helper.socket_path() == Path("/tmp/pax-iterm2-test/helper.sock")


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
    assert variants[0] == "pax working · 12s · shell 1s · main*↑2↓1"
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
    assert blocked[0] == "pax approval: shell · waiting 20s · 1 approval"
    assert "12s" not in blocked[0]
    assert helper.compose_hud(
        {"pax_state": "approval", "pax_blocked": "approval: shell"},
        fields=["13"],
        now=1000.0,
    ) == ["pax approval needed"]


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
