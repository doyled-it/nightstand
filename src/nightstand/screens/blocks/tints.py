"""The one target palette, and the ordered dither that draws it on six inks.

The panel shows black, white, red, yellow, green and blue only. A "tint" (the
sky behind the weather, the Claude orange, a calendar's own color) is drawn as a
fixed pattern of those inks. ``TARGETS`` is the single table of such colors; no
other palette exists. Drawing code paints a target as its exact RGB (``T(name)``)
and ``apply_tints`` swaps every pixel of exactly that color for its pattern just
before the six-color snap, so a tint is never quantized as a flat fill.

The pattern is an ordered Bayer 8x8 dither (64 levels) whose phase is the
absolute screen pixel: the same color is the same texture in every tile and on
every redraw, and a partial redraw of a region leaves no seam. Each target's ink
mix is the set of up to three inks and the split of 64 pixels whose average in
linear light, over the panel's real (muted) ink colors, is nearest the target in
OKLab. A near-neutral target mixes black and white only, since grey made of
colored dots reads as colored noise.

``MIXES`` holds the precomputed mix of every target (``compute_mix`` is the
search, pinned against the table by a test). Calendar colors come from the hub at
run time, so ``Tints`` runs the coarse search (``RUNTIME_STEP``) for those,
cached per color in a bounded cache. Dithered pixels are pure inks, so a tile
never renders a color outside the six.
"""

from __future__ import annotations

import math
import re
from functools import cache, lru_cache
from itertools import combinations

from PIL import Image, ImageChops

from nightstand.palette import PANEL, PURE, RGB

BAYER = 8
CELLS = BAYER * BAYER
#: Run-time colors (a calendar's own) search in steps of this many of the 64
#: cells: 16 times fewer candidates than the exact search the fixed targets use,
#: and still deterministic. Pixels never depend on a time budget or cache state.
RUNTIME_STEP = 4
#: A calendar color the hub did not give (or gave badly) draws as this target.
FALLBACK = "track"
_HEX = re.compile(r"#[0-9a-fA-F]{6}")


def _hex(value: str) -> RGB:
    value = value.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


def toward_white(hex_: str, amount: float) -> str:
    """``hex_`` blended toward white by ``amount`` (0 none, 1 white)."""
    r, g, b = _hex(hex_)
    r, g, b = (round(c + (255 - c) * amount) for c in (r, g, b))
    return f"#{r:02x}{g:02x}{b:02x}"


#: Every target color: name to hex. The Claude orange is Anthropic's own
#: ``--clay-primary``; the calendar colors are invented samples (a real calendar
#: brings its own).
TARGETS: dict[str, str] = {
    "claude": "#d97757",
    "sky_clear": "#b4d6f2",
    "sky_cloud": "#d6dde4",
    "sky_rain": "#bdd0e6",
    "band_clear": "#c2ddf5",
    "band_cloud": "#c9d2da",
    "band_rain": "#bdcee3",
    "cloud_grey": "#97a0aa",
    "cloud_pale": "#dde2e7",
    "band_time": "#d9d9d4",
    "band_temp": "#f3c0b0",
    "band_garage": "#e0d2b8",
    "band_litter": "#c4e6c9",
    "band_printer": "#c5d1f6",
    "band_calendar": "#d9d0ef",
    "track": "#c3c3bf",
    "bar_bg": "#d3d3cf",
    "dial_off": "#4a4a48",
    "wall": "#a9524a",
    "door": "#d9dde1",
}
SAMPLE_CALENDARS = {
    "Work": "#3b7dd8",
    "Home": "#3fa05b",
    "Family": "#f0705a",
    "Music": "#9a4fb8",
}
for _name, _hex_value in SAMPLE_CALENDARS.items():
    TARGETS["cal_" + _name] = _hex_value
    TARGETS["cal_" + _name + "_light"] = toward_white(_hex_value, 0.72)

TARGET_RGB: dict[str, RGB] = {name: _hex(h) for name, h in TARGETS.items()}


def T(name: str) -> RGB:  # noqa: N802 (a palette lookup reads best as a constant)
    """The draw color of a target: its exact RGB, dithered by ``apply_tints``."""
    return TARGET_RGB[name]


# --- the ink mix search -------------------------------------------------------


def _lin(c: float) -> float:
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _oklab(rgb) -> tuple[float, float, float]:
    r, g, b = (_lin(c) for c in rgb)
    l_ = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (
        0.2104542553 * l_ + 0.7936177850 * m - 0.0040720468 * s,
        1.9779984951 * l_ - 2.4285922050 * m + 0.4505937099 * s,
        0.0259040371 * l_ + 0.7827717662 * m - 0.8086757660 * s,
    )


#: Inks dark to light by their panel look; the order fixes which Bayer
#: thresholds each ink gets.
INK_ORDER = sorted(PANEL, key=lambda n: _oklab(PANEL[n])[0])
_INK_LIN = {n: tuple(_lin(c) for c in PANEL[n]) for n in PANEL}


def compute_mix(hex_: str, step: int = 1) -> tuple[tuple[str, int], ...]:
    """The best ink split of 64 pixels for ``hex_``: ``((ink, count), ...)``.

    ``step`` restricts the counts to multiples of it (1 is the exact search).
    Ties keep the first candidate, so the result is deterministic.
    """
    target = _oklab(_hex(hex_))
    pool = ["black", "white"] if math.hypot(target[1], target[2]) < 0.02 else INK_ORDER
    best = None
    for trio in combinations(pool, min(3, len(pool))):
        lins = [_INK_LIN[i] for i in trio]
        if len(trio) == 2:
            counts = [(a, CELLS - a) for a in range(0, CELLS + 1, step)]
        else:
            counts = [
                (a, b, CELLS - a - b)
                for a in range(0, CELLS + 1, step)
                for b in range(0, CELLS + 1 - a, step)
            ]
        for cnt in counts:
            lin = [
                sum(c * ink[k] for c, ink in zip(cnt, lins, strict=True)) / CELLS
                for k in range(3)
            ]
            srgb = [
                255 * (12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055)
                for v in lin
            ]
            lab = _oklab(srgb)
            err = sum((x - y) ** 2 for x, y in zip(lab, target, strict=True))
            if best is None or err < best[0] - 1e-12:
                best = (err, trio, cnt)
    assert best is not None
    _, trio, cnt = best
    mix = {ink: c for ink, c in zip(trio, cnt, strict=True) if c}
    return tuple((ink, mix[ink]) for ink in INK_ORDER if ink in mix)


#: Generated by ``compute_mix`` over ``TARGETS`` (pinned by a test).
MIXES: dict[str, tuple[tuple[str, int], ...]] = {
    "claude": (("red", 46), ("yellow", 11), ("white", 7)),
    "sky_clear": (("blue", 15), ("white", 49)),
    "sky_cloud": (("black", 7), ("white", 57)),
    "sky_rain": (("blue", 17), ("white", 47)),
    "band_clear": (("blue", 10), ("white", 54)),
    "band_cloud": (("black", 14), ("white", 50)),
    "band_rain": (("blue", 18), ("white", 46)),
    "cloud_grey": (("black", 37), ("white", 27)),
    "cloud_pale": (("black", 4), ("white", 60)),
    "band_time": (("black", 9), ("white", 55)),
    "band_temp": (("red", 17), ("yellow", 7), ("white", 40)),
    "band_garage": (("red", 5), ("yellow", 20), ("white", 39)),
    "band_litter": (("green", 2), ("yellow", 15), ("white", 47)),
    "band_printer": (("blue", 15), ("white", 49)),
    "band_calendar": (("blue", 12), ("white", 52)),
    "track": (("black", 21), ("white", 43)),
    "bar_bg": (("black", 12), ("white", 52)),
    "dial_off": (("black", 60), ("white", 4)),
    "wall": (("blue", 7), ("red", 53), ("yellow", 4)),
    "door": (("black", 7), ("white", 57)),
    "cal_Work": (("blue", 54), ("white", 10)),
    "cal_Work_light": (("blue", 10), ("white", 54)),
    "cal_Home": (("green", 45), ("yellow", 19)),
    "cal_Home_light": (("green", 6), ("yellow", 5), ("white", 53)),
    "cal_Family": (("red", 47), ("yellow", 7), ("white", 10)),
    "cal_Family_light": (("red", 7), ("white", 57)),
    "cal_Music": (("blue", 40), ("red", 19), ("white", 5)),
    "cal_Music_light": (("blue", 9), ("red", 3), ("white", 52)),
}

_FIXED = frozenset(TARGET_RGB.values())


# --- the pattern --------------------------------------------------------------


def _bayer(n: int) -> list[list[int]]:
    m = [[0]]
    while len(m) < n:
        size = len(m)
        out = [[0] * (2 * size) for _ in range(2 * size)]
        for y in range(size):
            for x in range(size):
                v = m[y][x]
                out[y][x] = 4 * v
                out[y][x + size] = 4 * v + 2
                out[y + size][x] = 4 * v + 3
                out[y + size][x + size] = 4 * v + 1
        m = out
    return m


BAYER_M = _bayer(BAYER)


@cache
def _pattern(mix: tuple[tuple[str, int], ...]) -> Image.Image:
    """An 800x480 pattern for ``mix``, phase fixed to the absolute pixel."""
    bands: list[tuple[int, int, RGB]] = []
    lo = 0
    for ink, count in mix:
        bands.append((lo, lo + count, PURE[ink]))
        lo += count
    cell = Image.new("RGB", (BAYER, BAYER))
    for y in range(BAYER):
        for x in range(BAYER):
            t = BAYER_M[y][x]
            cell.putpixel((x, y), next(c for a, b, c in bands if a <= t < b))
    strip = Image.new("RGB", (800, BAYER))
    for x in range(0, 800, BAYER):
        strip.paste(cell, (x, 0))
    full = Image.new("RGB", (800, 480))
    for y in range(0, 480, BAYER):
        full.paste(strip, (0, y))
    return full


def _exact(channel: Image.Image, value: int) -> Image.Image:
    return channel.point([255 if i == value else 0 for i in range(256)])


class Tints:
    """The colors one render draws: the fixed targets plus run-time ones.

    ``color`` and ``light`` register a calendar's hex and return the RGB to draw
    with. A hex that is not ``#rrggbb`` draws as the fallback target. A color
    that is exactly a pure ink stays a solid ink and registers nothing.
    """

    def __init__(self) -> None:
        self._mixes: dict[RGB, tuple[tuple[str, int], ...]] = {}

    def color(self, hex_: object) -> RGB:
        if not isinstance(hex_, str) or not _HEX.fullmatch(hex_):
            return T(FALLBACK)
        return self._register(hex_)

    def light(self, hex_: object) -> RGB:
        if not isinstance(hex_, str) or not _HEX.fullmatch(hex_):
            return T(FALLBACK)
        return self._register(toward_white(hex_, 0.72))

    def _register(self, hex_: str) -> RGB:
        rgb = _hex(hex_)
        if rgb in PURE.values() or rgb in _FIXED:
            return rgb
        if rgb not in self._mixes:
            self._mixes[rgb] = _runtime_mix(hex_.lower())
        return rgb

    def items(self):
        return self._mixes.items()


@lru_cache(maxsize=64)
def _runtime_mix(hex_: str) -> tuple[tuple[str, int], ...]:
    return compute_mix(hex_, RUNTIME_STEP)


def apply_tints(img: Image.Image, tints: Tints) -> Image.Image:
    """Replace every pixel that is exactly a target color by its dither."""
    out = img.convert("RGB")
    if out.width > 800 or out.height > 480:
        raise ValueError("tints cover at most the 800x480 panel")
    present = {color for _, color in out.getcolors(maxcolors=1 << 24)}
    r, g, b = out.split()
    wanted = [(rgb, MIXES[name]) for name, rgb in TARGET_RGB.items()]
    wanted += list(tints.items())
    for rgb, mix in wanted:
        if rgb not in present:
            continue
        mask = ImageChops.multiply(
            ImageChops.multiply(_exact(r, rgb[0]), _exact(g, rgb[1])),
            _exact(b, rgb[2]),
        )
        out.paste(_pattern(mix).crop((0, 0, out.width, out.height)), (0, 0), mask)
    return out
