"""EMOTE wordmark: 5-line block letters, soundwave flanks, coral→amber truecolor."""

from __future__ import annotations

import os
import sys

from . import __version__

# 5-line block-letter wordmark, flanked by equalizer-style soundwaves.
_ART = [
    "    ▂   ▆   █▀▀▀▀  █▄   ▄█  ▄█▀▀█▄  ▀▀█▀▀  █▀▀▀▀   ▆   ▂    ",
    "    █ ▂ █   █      █ ▀▄▀ █  █    █    █    █       █ ▂ █    ",
    "  ▅ █ █ █   █▀▀▀   █  ▀  █  █    █    █    █▀▀▀    █ █ █ ▅  ",
    "▃ █ █ █ █   █      █     █  █    █    █    █       █ █ █ █ ▃",
    "█ █ █ █ █   █▄▄▄▄  █     █  ▀█▄▄█▀    █    █▄▄▄▄   █ █ █ █ █",
]

_STRAP = "your code, spoken with feeling"

# gradient endpoints: warm coral -> amber
_CORAL = (255, 95, 86)
_AMBER = (255, 196, 61)


def _lerp(a: int, b: int, t: float) -> int:
    return round(a + (b - a) * t)


def _gradient_line(line: str, width: int) -> str:
    """Color each non-space char by its column position across the gradient."""
    out: list[str] = []
    span = max(width - 1, 1)
    for col, ch in enumerate(line):
        if ch == " ":
            out.append(ch)
            continue
        t = col / span
        r = _lerp(_CORAL[0], _AMBER[0], t)
        g = _lerp(_CORAL[1], _AMBER[1], t)
        b = _lerp(_CORAL[2], _AMBER[2], t)
        out.append(f"\x1b[38;2;{r};{g};{b}m{ch}")
    out.append("\x1b[0m")
    return "".join(out)


def should_color(stream=None) -> bool:
    """Truecolor only for a real TTY, without NO_COLOR, on a non-dumb terminal."""
    stream = stream or sys.stdout
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM") == "dumb":
        return False
    return bool(getattr(stream, "isatty", lambda: False)())


def render(color: bool) -> str:
    """The logo as a string: wordmark, strapline, version. Plain ASCII when color=False."""
    width = max(len(line) for line in _ART)
    strap = f"{_STRAP}  ·  v{__version__}"
    pad = " " * max((width - len(strap)) // 2, 0)
    lines: list[str] = []
    if color:
        lines.extend(_gradient_line(line, width) for line in _ART)
        lines.append("")
        lines.append(f"{pad}\x1b[2;3m{strap}\x1b[0m")
    else:
        lines.extend(_ART)
        lines.append("")
        lines.append(pad + strap)
    return "\n".join(lines)
