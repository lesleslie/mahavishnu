"""Tests for the Pax activity_prefix plugin's footer context and activity styling."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import types

import pytest

pytestmark = pytest.mark.unit

_PLUGIN = (
    Path(__file__).resolve().parents[3]
    / ".pax"
    / "home-assets"
    / "pax"
    / "plugins"
    / "activity_prefix.py"
)

MUTED = "MUTED"
SUCCESS = "SUCCESS"
WARNING = "WARNING"
ERROR = "ERROR"


def _stub_module(name: str) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__path__ = []  # ty: ignore[missing-attribute]
    return module


def _load_plugin(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[types.ModuleType, type, types.ModuleType]:
    """Import activity_prefix.py with a light stub of the Pax plugin API."""
    theme = _stub_module("pydantic_ai_pax.ui.rendering.theme")
    theme.SUCCESS = SUCCESS  # ty: ignore[missing-attribute]
    theme.WARNING = WARNING  # ty: ignore[missing-attribute]
    theme.ERROR = ERROR  # ty: ignore[missing-attribute]
    theme.MUTED = MUTED  # ty: ignore[missing-attribute]

    class Plugin:
        def __init__(self, host: object = None) -> None:
            self.host = host

    def enabled_settings(plugins: object, name: str, model: type) -> object | None:
        rows = plugins.listing() if plugins is not None else []  # ty: ignore[missing-attribute]
        row = next(
            (
                row
                for row in rows
                if row.name == name and row.status == "on"  # ty: ignore[missing-attribute]
            ),
            None,
        )
        if row is None or row.settings is None:  # ty: ignore[missing-attribute]
            return None
        return model.model_validate(row.settings.model_dump())  # ty: ignore[missing-attribute]

    class CompactionSettings:
        @classmethod
        def model_validate(cls, data: dict[str, object]) -> types.SimpleNamespace:
            return types.SimpleNamespace(
                threshold_tokens=data.get("threshold_tokens"),
                threshold=data.get("threshold", 0.85),
            )

    class FakeStatus:
        def __init__(
            self,
            *,
            tokens: int | None,
            window: int | None,
            estimated: bool = False,
            alert: bool = False,
            activity: str = "ready",
            model: str = "minimax:DeepSeek-Flash",
            trust: str = "trusted",
            context_parts: list[tuple[str, str]] | None = None,
        ) -> None:
            self.context_tokens = tokens
            self.window = window
            self.context_estimated = estimated
            self.context_alert = alert
            self.activity = activity
            self.model = model
            self.agent = None
            self.interrupting = None
            self._trust = trust
            self._context_parts = context_parts

        def sub_agent(self) -> None:
            return None

        def trust(self) -> str:
            return self._trust

        def _context_text(self) -> str:
            prefix = "~" if self.context_estimated else ""
            return f"{prefix}{self.context_tokens}/{self.window}"

        def _fields(
            self,
        ) -> tuple[dict[str, list[tuple[str, str]]], dict[str, list[tuple[str, str]]]]:
            fields: dict[str, list[tuple[str, str]]] = {
                "activity": [(MUTED, self.activity)],
                "model": [(MUTED, self.model)],
                "workspace": [
                    (MUTED, "~/Projects/x"),
                    (MUTED, " | "),
                    (MUTED, self._trust),
                ],
                "context": self._context_parts
                or [
                    (MUTED, "context: "),
                    (MUTED, self._context_text()),
                    (MUTED, " tokens"),
                ],
            }
            shorter = {"context": [(MUTED, self._context_text())]}
            return fields, shorter

    plugins = _stub_module("pydantic_ai_pax.plugins")
    plugins.Plugin = Plugin  # ty: ignore[missing-attribute]
    plugins.enabled_settings = enabled_settings  # ty: ignore[missing-attribute]
    compaction = _stub_module("pydantic_ai_pax.builtin_plugins.compaction")
    compaction.CompactionSettings = CompactionSettings  # ty: ignore[missing-attribute]
    status_module = _stub_module("pydantic_ai_pax.ui.rendering.status")
    status_module.Status = FakeStatus  # ty: ignore[missing-attribute]
    rendering = _stub_module("pydantic_ai_pax.ui.rendering")
    rendering.theme = theme  # ty: ignore[missing-attribute]
    rendering.status = status_module  # ty: ignore[missing-attribute]
    ui = _stub_module("pydantic_ai_pax.ui")
    ui.rendering = rendering  # ty: ignore[missing-attribute]
    builtin = _stub_module("pydantic_ai_pax.builtin_plugins")
    builtin.compaction = compaction  # ty: ignore[missing-attribute]
    pax = _stub_module("pydantic_ai_pax")
    pax.plugins = plugins  # ty: ignore[missing-attribute]
    pax.ui = ui  # ty: ignore[missing-attribute]
    pax.builtin_plugins = builtin  # ty: ignore[missing-attribute]
    for name, module in {
        "pydantic_ai_pax": pax,
        "pydantic_ai_pax.plugins": plugins,
        "pydantic_ai_pax.builtin_plugins": builtin,
        "pydantic_ai_pax.builtin_plugins.compaction": compaction,
        "pydantic_ai_pax.ui": ui,
        "pydantic_ai_pax.ui.rendering": rendering,
        "pydantic_ai_pax.ui.rendering.theme": theme,
        "pydantic_ai_pax.ui.rendering.status": status_module,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)

    spec = importlib.util.spec_from_file_location(
        "pax_activity_prefix_plugin_test", _PLUGIN
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, FakeStatus, theme


def _host(*, status: str = "on", **settings: object) -> types.SimpleNamespace:
    rows = [
        types.SimpleNamespace(
            name="compaction",
            status=status,
            settings=types.SimpleNamespace(model_dump=lambda: dict(settings)),
        )
    ]
    return types.SimpleNamespace(plugins=types.SimpleNamespace(listing=lambda: rows))


def test_recolor_context_handles_tokens_stripped_by_the_launcher(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, _, _ = _load_plugin(monkeypatch)
    assert plugin._recolor_context(
        [(MUTED, "context: "), (MUTED, "244k/1m")], SUCCESS
    ) == [(MUTED, "context: "), (SUCCESS, "244k/1m")]


def test_recolor_context_handles_tokens_suffix_and_short_form(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, _, _ = _load_plugin(monkeypatch)
    labelled = [
        (MUTED, "context: "),
        (MUTED, "244k/1m"),
        (MUTED, " tokens"),
    ]
    assert plugin._recolor_context(labelled, WARNING) == [
        (MUTED, "context: "),
        (WARNING, "244k/1m"),
        (MUTED, " tokens"),
    ]
    assert plugin._recolor_context([(MUTED, "244k/1m")], ERROR) == [(ERROR, "244k/1m")]


@pytest.mark.parametrize(
    ("tokens", "expected"),
    [
        (0, SUCCESS),
        (637_499, SUCCESS),
        (637_500, WARNING),
        (764_999, WARNING),
        (765_000, ERROR),
        (849_999, ERROR),
        (850_000, f"bold {ERROR}"),
    ],
)
def test_context_style_bands_against_the_default_auto_compact_ceiling(
    monkeypatch: pytest.MonkeyPatch, tokens: int, expected: str
) -> None:
    # No host: threshold 0.85 x 1_000_000 window = 850_000 ceiling.
    plugin, _, _ = _load_plugin(monkeypatch)
    shown = types.SimpleNamespace(context_tokens=tokens, window=1_000_000)
    assert plugin._context_style(shown, None) == expected


def test_context_style_uses_threshold_tokens_over_the_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A locally capped 512k ceiling: 78% of the cap is yellow even though 400k is
    # only 40% of the model's 1M window.
    plugin, _, _ = _load_plugin(monkeypatch)
    host = _host(threshold_tokens=512_000)
    assert plugin._context_ceiling(host, 1_000_000) == 512_000
    assert (
        plugin._context_style(
            types.SimpleNamespace(context_tokens=400_000, window=1_000_000), host
        )
        == WARNING
    )
    assert (
        plugin._context_style(
            types.SimpleNamespace(context_tokens=512_000, window=1_000_000), host
        )
        == f"bold {ERROR}"
    )


def test_context_ceiling_follows_threshold_and_caps_at_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, _, _ = _load_plugin(monkeypatch)
    assert plugin._context_ceiling(_host(threshold=0.5), 1_000_000) == 500_000
    assert (
        plugin._context_ceiling(_host(threshold_tokens=2_000_000), 1_000_000)
        == 1_000_000
    )
    assert plugin._context_ceiling(_host(threshold=1.5), 1_000_000) == 850_000
    # Compaction off: no auto-compact ceiling, so the full window is the ceiling.
    assert plugin._context_ceiling(_host(status="off"), 1_000_000) == 1_000_000


def test_context_style_keeps_estimated_bands_and_mutes_unknowns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, _, _ = _load_plugin(monkeypatch)
    estimated = types.SimpleNamespace(
        context_tokens=700_000, window=1_000_000, context_estimated=True
    )
    assert plugin._context_style(estimated, None) == WARNING
    unknown = types.SimpleNamespace(
        context_tokens=None, window=1_000_000, context_alert=True
    )
    assert plugin._context_style(unknown, None) == MUTED
    no_window = types.SimpleNamespace(
        context_tokens=700_000, window=None, context_alert=True
    )
    assert plugin._context_style(no_window, None) == MUTED


def test_install_recolors_the_two_part_footer_context_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin, FakeStatus, _ = _load_plugin(monkeypatch)
    status = FakeStatus(
        tokens=700_000,
        window=1_000_000,
        activity="ready",
        context_parts=[(MUTED, "context: "), (MUTED, "700k/1m")],
    )
    plugin.install(None)
    fields, shorter = status._fields()
    assert fields["context"] == [(MUTED, "context: "), (WARNING, "700k/1m")]
    assert shorter["context"] == [(WARNING, "700000/1000000")]
    assert fields["activity"] == [(MUTED, "pax: ready")]
    assert fields["workspace"] == [
        (MUTED, "~/Projects/x"),
        (MUTED, ": "),
        (SUCCESS, "trusted"),
    ]
    assert fields["model"] == [(MUTED, "minimax: DeepSeek-Flash")]
