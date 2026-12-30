"""Paint colour codes printed to the terminal in the colour they name.

When an answer, a tool result, a command output or a prompt shows a colour code
— `#000AAA`, `#0af`, `#RRGGBBAA`, `rgb(0, 128, 255)`, `rgba(...)`,
`hsl(120, 100%, 25%)` — the code itself prints in that colour, so a wall of hex
values reads as the palette it describes. A colour name after a dot —
`color.BLUE`, `ansi.BRIGHT_RED`, `Colours.rebeccapurple` — paints just the word
after the dot, leaving the `color.` prefix alone. The text is unchanged; only the
token's foreground colour is set, and the foreground it interrupted (a heading's
colour, or none) is restored after it.

Two narrow patches, both idempotent across reloads:

- `Console._render_buffer` paints colour codes in Rich-rendered output: tool
  rows, command output, code blocks and the echoed prompt.
- Termflow's `Renderer._write` / `Renderer._writeln` paint the Markdown that
  the assistant streams, and every re-render of saved history.
"""

from __future__ import annotations

import colorsys
import re
from typing import TYPE_CHECKING

from rich.color import Color
from rich.console import Console
from rich.segment import Segment
from rich.style import Style
from termflow import Renderer

from pydantic_ai_pax.plugins import Plugin
from pydantic_ai_pax.ui.rendering.rendering import MarkdownPipeline

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from pydantic_ai.capabilities import AgentCapability

_HEX = re.compile(
    r'(?<![0-9A-Za-z_#])#(?:[0-9A-Fa-f]{8}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{4}|[0-9A-Fa-f]{3})(?![0-9A-Za-z_])'
)
_FUNC = re.compile(r'(?<![0-9A-Za-z_#])(?:rgba?|hsla?)\([^()\n]{1,60}\)(?![0-9A-Za-z_])')
_COLOR_CODE_RE = re.compile(
    f'(?P<code>{_HEX.pattern}|{_FUNC.pattern})|(?<=\\.)(?P<name>[A-Za-z][A-Za-z0-9_]*)'
)

_NAMED_COLOR_TABLE = (
    'aliceblue:f0f8ff antiquewhite:faebd7 aqua:00ffff aquamarine:7fffd4 azure:f0ffff beige:f5f5dc '
    'bisque:ffe4c4 black:000000 blanchedalmond:ffebcd blue:0000ff blueviolet:8a2be2 brown:a52a2a '
    'burlywood:deb887 cadetblue:5f9ea0 chartreuse:7fff00 chocolate:d2691e coral:ff7f50 '
    'cornflowerblue:6495ed cornsilk:fff8dc crimson:dc143c cyan:00ffff darkblue:00008b darkcyan:008b8b '
    'darkgoldenrod:b8860b darkgray:a9a9a9 darkgreen:006400 darkgrey:a9a9a9 darkkhaki:bdb76b '
    'darkmagenta:8b008b darkolivegreen:556b2f darkorange:ff8c00 darkorchid:9932cc darkred:8b0000 '
    'darksalmon:e9967a darkseagreen:8fbc8f darkslateblue:483d8b darkslategray:2f4f4f '
    'darkslategrey:2f4f4f darkturquoise:00ced1 darkviolet:9400d3 deeppink:ff1493 deepskyblue:00bfff '
    'dimgray:696969 dimgrey:696969 dodgerblue:1e90ff firebrick:b22222 floralwhite:fffaf0 '
    'forestgreen:228b22 fuchsia:ff00ff gainsboro:dcdcdc ghostwhite:f8f8ff gold:ffd700 goldenrod:daa520 '
    'gray:808080 green:008000 greenyellow:adff2f grey:808080 honeydew:f0fff0 hotpink:ff69b4 '
    'indianred:cd5c5c indigo:4b0082 ivory:fffff0 khaki:f0e68c lavender:e6e6fa lavenderblush:fff0f5 '
    'lawngreen:7cfc00 lemonchiffon:fffacd lightblue:add8e6 lightcoral:f08080 lightcyan:e0ffff '
    'lightgoldenrodyellow:fafad2 lightgray:d3d3d3 lightgreen:90ee90 lightgrey:d3d3d3 lightpink:ffb6c1 '
    'lightsalmon:ffa07a lightseagreen:20b2aa lightskyblue:87cefa lightslategray:778899 '
    'lightslategrey:778899 lightsteelblue:b0c4de lightyellow:ffffe0 lime:00ff00 limegreen:32cd32 '
    'linen:faf0e6 magenta:ff00ff maroon:800000 mediumaquamarine:66cdaa mediumblue:0000cd '
    'mediumorchid:ba55d3 mediumpurple:9370db mediumseagreen:3cb371 mediumslateblue:7b68ee '
    'mediumspringgreen:00fa9a mediumturquoise:48d1cc mediumvioletred:c71585 midnightblue:191970 '
    'mintcream:f5fffa mistyrose:ffe4e1 moccasin:ffe4b5 navajowhite:ffdead navy:000080 oldlace:fdf5e6 '
    'olive:808000 olivedrab:6b8e23 orange:ffa500 orangered:ff4500 orchid:da70d6 palegoldenrod:eee8aa '
    'palegreen:98fb98 paleturquoise:afeeee palevioletred:db7093 papayawhip:ffefd5 peachpuff:ffdab9 '
    'peru:cd853f pink:ffc0cb plum:dda0dd powderblue:b0e0e6 purple:800080 rebeccapurple:663399 '
    'red:ff0000 rosybrown:bc8f8f royalblue:4169e1 saddlebrown:8b4513 salmon:fa8072 sandybrown:f4a460 '
    'seagreen:2e8b57 seashell:fff5ee sienna:a0522d silver:c0c0c0 skyblue:87ceeb slateblue:6a5acd '
    'slategray:708090 slategrey:708090 snow:fffafa springgreen:00ff7f steelblue:4682b4 tan:d2b48c '
    'teal:008080 thistle:d8bfd8 tomato:ff6347 turquoise:40e0d0 violet:ee82ee wheat:f5deb3 '
    'white:ffffff whitesmoke:f5f5f5 yellow:ffff00 yellowgreen:9acd32 '
    'brightblack:555555 brightred:ff5555 brightgreen:55ff55 brightyellow:ffff55 '
    'brightblue:5555ff brightmagenta:ff55ff brightcyan:55ffff brightwhite:ffffff'
)
_NAMED_COLORS = {
    name: (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))
    for name, value in (pair.split(':') for pair in _NAMED_COLOR_TABLE.split())
}

_ESCAPE_RE = re.compile(r'\x1b\[[0-9;:?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-_]')
_SGR_RE = re.compile(r'\x1b\[([0-9;:]*)m')

_RGB_CHANNELS = 3
_PERCENT_MAX = 255.0
_HSL_PERCENT = 100.0
_DEGREES = 360.0

_CONSOLE_ATTR = '_pax_color_codes_render_buffer'
_WRITE_ATTR = '_pax_color_codes_write'
_WRITELN_ATTR = '_pax_color_codes_writeln'
_PIPELINE_ATTR = '_pax_color_codes_pipeline_init'
_PAINT_FLAG = '_pax_color_codes_paint'


def _parse_color_code(code: str) -> tuple[int, int, int] | None:
    """The RGB `code` names, or `None` if it is not a colour code."""
    if code.startswith('#'):
        digits = code[1:]
        if len(digits) not in (3, 4, 6, 8) or any(char not in '0123456789abcdefABCDEF' for char in digits):
            return None
        if len(digits) in (3, 4):
            digits = ''.join(char * 2 for char in digits[:3])
        return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)
    name, _, inner = code.partition('(')
    args = [arg for arg in re.split(r'[,\s/]+', inner[:-1].strip()) if arg]
    try:
        if name in ('rgb', 'rgba'):
            if len(args) not in (_RGB_CHANNELS, _RGB_CHANNELS + 1):
                return None
            channels = []
            for arg in args[:_RGB_CHANNELS]:
                value = float(arg[:-1]) * (_PERCENT_MAX / 100) if arg.endswith('%') else float(arg)
                channels.append(max(0, min(255, round(value))))
            return channels[0], channels[1], channels[2]
        if name in ('hsl', 'hsla'):
            if len(args) not in (_RGB_CHANNELS, _RGB_CHANNELS + 1):
                return None
            hue = args[0][:-3] if args[0].endswith('deg') else args[0]
            hue = float(hue) % _DEGREES

            def percent(arg: str) -> float:
                value = float(arg[:-1]) if arg.endswith('%') else float(arg)
                return max(0.0, min(_HSL_PERCENT, value)) / _HSL_PERCENT

            red, green, blue = colorsys.hls_to_rgb(hue / _DEGREES, percent(args[2]), percent(args[1]))
            return round(red * 255), round(green * 255), round(blue * 255)
    except ValueError:
        return None
    return None


def _parse_named_color(word: str) -> tuple[int, int, int] | None:
    """The RGB a dotted colour name (`BLUE`, `bright_red`, `rebeccapurple`) names, or `None`."""
    return _NAMED_COLORS.get(word.lower().replace('_', '').replace('-', ''))


def _matched_color(match: re.Match[str]) -> tuple[int, int, int] | None:
    """The RGB the matched colour token names, or `None` for a dotted word that is not a colour name."""
    name = match.group('name')
    if name is not None:
        return _parse_named_color(name)
    return _parse_color_code(match.group())


def _may_contain_color(text: str) -> bool:
    """Whether `text` has a character any colour code or dotted name starts with."""
    return '#' in text or '(' in text or '.' in text


def _sgr_foreground(params: str, current: str | None) -> str | None:
    """The foreground SGR parameters after `params`, given the foreground `current` in effect."""
    if ':' in params:
        return current
    values = params.split(';')
    foreground = current
    index = 0
    while index < len(values):
        raw = values[index] or '0'
        index += 1
        if not raw.isdigit():
            continue
        code = int(raw)
        if code in (0, 39):
            foreground = None
        elif 30 <= code <= 37 or 90 <= code <= 97:
            foreground = str(code)
        elif code in (38, 48, 58):
            # Extended colour: `5;n` (256-colour) or `2;r;g;b` (truecolor); the same shape follows 48/58.
            mode = values[index] if index < len(values) else ''
            if mode == '5' and index + 1 < len(values):
                if code == 38:
                    foreground = f'{code};5;{values[index + 1]}'
                index += 2
            elif mode == '2' and index + 3 < len(values):
                if code == 38:
                    channels = ';'.join(values[index + 1 : index + 4])
                    foreground = f'{code};2;{channels}'
                index += 4
    return foreground


def _paint_plain(plain: str, out: list[str], foreground: str | None) -> None:
    """Append `plain` to `out`, each colour code in it painted and the foreground `foreground` restored after."""
    position = 0
    for match in _COLOR_CODE_RE.finditer(plain):
        rgb = _matched_color(match)
        if rgb is None:
            continue
        out.append(plain[position : match.start()])
        out.append(f'\x1b[38;2;{rgb[0]};{rgb[1]};{rgb[2]}m')
        out.append(match.group())
        out.append(f'\x1b[{foreground}m' if foreground else '\x1b[39m')
        position = match.end()
    out.append(plain[position:])


def paint_ansi(text: str) -> str:
    """Paint colour codes in ANSI `text` (Termflow's Markdown), leaving escapes and other text alone."""
    if not _may_contain_color(text) or ('\x1b' not in text and not _COLOR_CODE_RE.search(text)):
        return text
    out: list[str] = []
    foreground: str | None = None
    position = 0
    for match in _ESCAPE_RE.finditer(text):
        _paint_plain(text[position : match.start()], out, foreground)
        sequence = match.group()
        out.append(sequence)
        sgr = _SGR_RE.fullmatch(sequence)
        if sgr is not None:
            foreground = _sgr_foreground(sgr.group(1), foreground)
        position = match.end()
    _paint_plain(text[position:], out, foreground)
    return ''.join(out)


def _paint_segments(buffer: Iterable[Segment]) -> Iterator[Segment]:
    """Yield `buffer`'s segments with colour codes in each text run painted."""
    for segment in buffer:
        text, style, control = segment
        if control or '\x1b' in text or not _may_contain_color(text):
            yield segment
            continue
        if not _COLOR_CODE_RE.search(text):
            yield segment
            continue
        position = 0
        for match in _COLOR_CODE_RE.finditer(text):
            rgb = _matched_color(match)
            if rgb is None:
                continue
            if match.start() > position:
                yield Segment(text[position : match.start()], style, control)
            painted = (style or Style()) + Style(color=Color.from_rgb(*rgb))
            yield Segment(match.group(), painted, control)
            position = match.end()
        if position < len(text):
            yield Segment(text[position:], style, control)


def _install_console() -> None:
    """Patch `Console._render_buffer` to paint colour codes in Rich-rendered output (idempotent)."""
    original = getattr(Console, _CONSOLE_ATTR, None)
    if original is None:
        original = Console._render_buffer
        setattr(Console, _CONSOLE_ATTR, original)

    def _render_buffer(self: Console, buffer: Iterable[Segment]) -> str:
        if self.color_system is not None:
            buffer = list(_paint_segments(buffer))
        return original(self, buffer)

    Console._render_buffer = _render_buffer  # type: ignore[method-assign]


def _install_renderer() -> None:
    """Patch Termflow's line writers to paint colour codes in streamed Markdown (idempotent)."""
    original_write = getattr(Renderer, _WRITE_ATTR, None)
    if original_write is None:
        original_write = Renderer._write
        setattr(Renderer, _WRITE_ATTR, original_write)
    original_writeln = getattr(Renderer, _WRITELN_ATTR, None)
    if original_writeln is None:
        original_writeln = Renderer._writeln
        setattr(Renderer, _WRITELN_ATTR, original_writeln)

    def _write(self: Renderer, text: str) -> None:
        if getattr(self, _PAINT_FLAG, True):
            text = paint_ansi(text)
        return original_write(self, text)

    def _writeln(self: Renderer, text: str = '') -> None:
        if getattr(self, _PAINT_FLAG, True):
            text = paint_ansi(text)
        return original_writeln(self, text)

    Renderer._write = _write  # type: ignore[method-assign]
    Renderer._writeln = _writeln  # type: ignore[method-assign]


def _install_pipeline() -> None:
    """Record whether each Markdown pipeline's console renders colour, so a no-colour run stays plain."""
    original = getattr(MarkdownPipeline, _PIPELINE_ATTR, None)
    if original is None:
        original = MarkdownPipeline.__init__
        setattr(MarkdownPipeline, _PIPELINE_ATTR, original)

    def __init__(self: MarkdownPipeline, **kwargs: object) -> None:
        original(self, **kwargs)
        renderer = getattr(self, '_renderer', None)
        console = kwargs.get('console')
        if renderer is not None and isinstance(console, Console):
            setattr(renderer, _PAINT_FLAG, console.color_system is not None)

    MarkdownPipeline.__init__ = __init__  # type: ignore[method-assign]


def install() -> None:
    """Install the patches (idempotent across reloads)."""
    _install_console()
    _install_renderer()
    _install_pipeline()


class ColorCodes(Plugin):
    """Print colour codes in the colour they name."""

    shapes_context = False

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        install()
        return ()
