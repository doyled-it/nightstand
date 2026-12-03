"""Fonts and word wrapping for the rendered screens.

The Inter static TTFs ship inside the package (see ``fonts/OFL.txt``). ``font``
loads a weight at a pixel size; ``wrap`` breaks a string into at most
``max_lines`` that each fit ``max_width``, ending the last line with an ellipsis
when text had to be dropped.
"""

from __future__ import annotations

import io
from datetime import datetime
from functools import cache
from importlib import resources
from typing import Literal

from PIL import ImageDraw, ImageFont

Weight = Literal["regular", "bold", "black"]

_FILES: dict[str, str] = {
    "regular": "Inter-Regular.ttf",
    "bold": "Inter-Bold.ttf",
    "black": "Inter-Black.ttf",
}

_ELLIPSIS = "…"


@cache
def _font_bytes(weight: Weight) -> bytes:
    return resources.files("nightstand.fonts").joinpath(_FILES[weight]).read_bytes()


def font(weight: Weight, size: int) -> ImageFont.FreeTypeFont:
    """Load an Inter weight at ``size`` pixels."""
    return ImageFont.truetype(io.BytesIO(_font_bytes(weight)), size)


def clock_time(when: datetime) -> str:
    """``9:46`` from a datetime: 12-hour wall-clock, no am/pm, zero-padded minutes.

    The frame already shows wall-clock times this way on the weather screen's sun
    row; the now-playing strip's ``ends 9:46`` uses the same style, dropping the
    am/pm suffix since the context (a track's end, soon) makes it unambiguous.
    """
    hour12 = when.hour % 12 or 12
    return f"{hour12}:{when.minute:02d}"


def clock12_parts(when: datetime) -> tuple[str, str]:
    """``("6:45", "PM")`` from a datetime, in the datetime's own zone.

    No locale and no ``%p``: midnight is 12 AM, noon 12 PM, the hour is never
    padded and the minutes always are.
    """
    return f"{when.hour % 12 or 12}:{when.minute:02d}", "AM" if when.hour < 12 else "PM"


def clock12(when: datetime) -> str:
    """``6:45 PM``: the 12-hour wall-clock with AM or PM, used on every board."""
    digits, suffix = clock12_parts(when)
    return f"{digits} {suffix}"


def wrap(
    draw: ImageDraw.ImageDraw,
    s: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
    max_lines: int,
) -> list[str]:
    """Wrap ``s`` to at most ``max_lines`` lines that fit ``max_width`` pixels.

    The last line ends with an ellipsis when words had to be dropped.
    """
    words = s.split()
    lines: list[str] = []
    current: list[str] = []
    overflowed = False

    for word in words:
        trial = " ".join([*current, word])
        if current and draw.textlength(trial, font=font) > max_width:
            lines.append(" ".join(current))
            current = [word]
            if len(lines) == max_lines:
                overflowed = True
                break
        else:
            current.append(word)

    if not overflowed and current:
        lines.append(" ".join(current))

    if overflowed or len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = _ellipsize(draw, lines[-1], font, max_width)

    # A line can still overrun the box when a single word is wider than
    # max_width and cannot be broken; ellipsize anything that still does not fit.
    return [_fit(draw, line, font, max_width) for line in lines]


def _fit(
    draw: ImageDraw.ImageDraw,
    line: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
) -> str:
    if draw.textlength(line, font=font) <= max_width:
        return line
    return _ellipsize(draw, line, font, max_width)


def _ellipsize(
    draw: ImageDraw.ImageDraw,
    line: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
) -> str:
    text = line
    while text and draw.textlength(text + _ELLIPSIS, font=font) > max_width:
        text = text[:-1].rstrip()
    return text + _ELLIPSIS
