"""Drawing helpers and glyphs shared by the block renderers.

Ported from the approved mockup's reference renderer at the same geometry. All
shapes are drawn aliased in pure inks or in a target color (see ``tints``); text
is Inter only, loaded through the renderer's font loader.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from PIL import ImageDraw, ImageFont

from nightstand.palette import PURE, RGB
from nightstand.screens.blocks.tints import T
from nightstand.text import Weight

K, W, R, Y, G, B = (
    PURE[n] for n in ("black", "white", "red", "yellow", "green", "blue")
)
#: Ink that reads on a body color; targets and white read black.
INK = {W: K, Y: K, G: K, R: W, B: W, K: W}

FontLoader = Callable[[Weight, int], ImageFont.FreeTypeFont]


@dataclass(frozen=True)
class Look:
    """How a block dresses its tile: the body, the header band and its text.

    ``band`` is a target color for a soft band (black text); ``None`` is the
    black band. ``plate`` insets a black plate on the body (white ink), used
    where text must not sit on a dither. ``meta`` is right-aligned band text.
    """

    body: RGB = W
    band: RGB | None = None
    plate: bool = False
    meta: str | None = None
    #: How the band title is drawn on a tinted band: "plain" (black text) or
    #: "outline" (white text with a solid black outline, which reads on the
    #: dither where plain text goes muddy).
    title: str = "plain"


#: The AM or PM beside a time's digits is this fraction of the digit size.
SUFFIX_RATIO = 0.6


def suffix_gap(size: float) -> float:
    return max(3.0, size * 0.1)


def cap(size: float) -> int:
    """Pixel height of Inter's capitals and digits at ``size``."""
    return int(round(size * 0.73))


class Pen:
    """A draw handle plus the font loader, with the helpers blocks share."""

    def __init__(self, draw: ImageDraw.ImageDraw, fonts: FontLoader) -> None:
        self.d = draw
        self._fonts = fonts
        self._cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}

    def font(self, weight: Weight, size: float) -> ImageFont.FreeTypeFont:
        key = (weight, max(1, int(size)))
        if key not in self._cache:
            self._cache[key] = self._fonts(key[0], key[1])
        return self._cache[key]

    def tw(self, text: str, font: ImageFont.FreeTypeFont) -> float:
        return self.d.textlength(text, font=font)

    def fit(
        self,
        text: str,
        weight: Weight,
        max_width: float,
        max_height: float = 9999,
        hi: int = 240,
        lo: int = 11,
    ) -> ImageFont.FreeTypeFont:
        """The largest font at which ``text`` fits the width and cap height."""
        text = text[:200]
        for size in range(int(hi), int(lo) - 1, -1):
            candidate = self.font(weight, size)
            if self.tw(text, candidate) <= max_width and cap(size) <= max_height:
                return candidate
        return self.font(weight, lo)

    def pick(
        self,
        options: tuple[str, ...],
        weight: Weight,
        max_width: float,
        high: int,
        low: int = 14,
    ) -> tuple[str, ImageFont.FreeTypeFont]:
        """The first of ``options`` that fits ``max_width`` at ``low`` or larger.

        Options run long to short; the last is returned (to be clipped) when none fits.
        """
        for text in options:
            font = self.fit(text, weight, max_width, 99, high, low)
            if self.tw(text, font) <= max_width:
                return text, font
        return options[-1], self.font(weight, low)

    def clip(self, text: str, font: ImageFont.FreeTypeFont, max_width: float) -> str:
        """``text`` cut with an ellipsis so it fits ``max_width``."""
        text = " ".join(text.split())[:200]
        if self.tw(text, font) <= max_width:
            return text
        lo, hi = 0, len(text)
        while lo < hi:  # the longest prefix that fits with the ellipsis
            mid = (lo + hi + 1) // 2
            if self.tw(text[:mid].rstrip() + "…", font) <= max_width:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo].rstrip() + "…" if lo else "…"

    def top(self, x, y, text, font, fill, a="l") -> None:
        """Draw ``text`` with the top of its digits and capitals at ``y``."""
        self.d.text((x, y + cap(font.size)), text, font=font, fill=fill, anchor=a + "s")

    def clock_width(self, parts: tuple[str, str], weight: Weight, size: float) -> float:
        """Width of ``Pen.clock`` for ``parts`` at digit size ``size``."""
        digits, suffix = parts
        sfont = self.font(weight, size * SUFFIX_RATIO)
        return (
            self.tw(digits, self.font(weight, size))
            + suffix_gap(size)
            + self.tw(suffix, sfont)
        )

    def clock(
        self, x, y, parts, weight: Weight, size: float, fill, *, mid=False
    ) -> float:
        """Draw ``("6:45", "PM")``: digits at ``size``, AM or PM beside them at 60
        percent, its top level with the digits' top (superscript style), so the
        digits keep their size. ``y`` is the digits' top, or their middle with
        ``mid``. Returns the right edge."""
        digits, suffix = parts
        font = self.font(weight, size)
        sfont = self.font(weight, size * SUFFIX_RATIO)
        top = y - cap(font.size) / 2 if mid else y
        self.top(x, top, digits, font, fill)
        sx = x + self.tw(digits, font) + suffix_gap(size)
        self.top(sx, top, suffix, sfont, fill)
        return sx + self.tw(suffix, sfont)

    def mid(self, x, y, text, font, fill, a="l") -> None:
        """Draw ``text`` with its capitals centred on ``y``."""
        self.d.text(
            (x, y + cap(font.size) / 2), text, font=font, fill=fill, anchor=a + "s"
        )

    def circle(self, cx, cy, r, fill=None, outline=None, width=1) -> None:
        self.d.ellipse(
            [cx - r, cy - r, cx + r, cy + r], fill=fill, outline=outline, width=width
        )

    def pill(self, x, y, text, font, fill, ink, padx=10, h=None, outline=None, a="l"):
        """A rounded label with its top at ``y``. Returns its width."""
        w = int(self.tw(text, font)) + 2 * padx
        h = h or cap(font.size) + 14
        x0 = x - w if a == "r" else x
        self.d.rounded_rectangle(
            [x0, y, x0 + w - 1, y + h - 1],
            h // 2,
            fill=fill,
            outline=outline,
            width=2 if outline else 0,
        )
        self.d.text(
            (x0 + w / 2, y + h / 2 + cap(font.size) / 2),
            text,
            font=font,
            fill=ink,
            anchor="ms",
        )
        return w


# --- glyphs -------------------------------------------------------------------


def _cloud_parts(cx, cy, s, g):
    base = (
        [cx - 0.5 * s - g, cy - 0.02 * s - g, cx + 0.5 * s + g, cy + 0.24 * s + g],
        0.13 * s + g,
    )
    discs = [
        (cx - 0.25 * s, cy + 0.0 * s, 0.2 * s + g),
        (cx + 0.0 * s, cy - 0.13 * s, 0.28 * s + g),
        (cx + 0.27 * s, cy + 0.01 * s, 0.19 * s + g),
    ]
    return base, discs


def cloud(p: Pen, cx, cy, s, fill=W, ring=K, ringw=3) -> None:
    for g, col in ((ringw, ring), (0, fill)):
        if col is None:
            continue
        base, discs = _cloud_parts(cx, cy, s, g)
        p.d.rounded_rectangle(base[0], base[1], fill=col)
        for dx, dy, r in discs:
            p.circle(dx, dy, r, fill=col)


def sun(p: Pen, cx, cy, s, col=Y) -> None:
    r = 0.24 * s
    p.circle(cx, cy, r, fill=col, outline=K, width=3)
    for i in range(8):
        a = i * math.pi / 4
        p0 = (cx + math.cos(a) * r * 1.38, cy + math.sin(a) * r * 1.38)
        p1 = (cx + math.cos(a) * r * 1.82, cy + math.sin(a) * r * 1.82)
        p.d.line([p0, p1], fill=K, width=max(3, int(s * 0.055)))
        p.circle(*p0, max(1, int(s * 0.027)), fill=K)
        p.circle(*p1, max(1, int(s * 0.027)), fill=K)


def moon(p: Pen, cx, cy, s, col=Y, stars=True, tilt=-38) -> None:
    """A crescent in the sun's drawn style: yellow fill, black outline, two stars.

    The crescent is the big disc minus an offset disc, built as one polygon (the
    outer arc, then the inner arc back) so it needs no sky color to cut with.
    """
    big = 0.3 * s
    small = 0.82 * big
    ux, uy = math.cos(math.radians(tilt)), math.sin(math.radians(tilt))
    dist = 0.5 * big
    c1x, c1y = cx + ux * dist, cy + uy * dist
    a = (big * big - small * small + dist * dist) / (2 * dist)
    h = math.sqrt(max(0.0, big * big - a * a))
    bx, by = cx + ux * a, cy + uy * a
    p_a = (bx - uy * h, by + ux * h)
    p_b = (bx + uy * h, by - ux * h)

    def arc(centre, radius, start, end, through) -> list[tuple[float, float]]:
        t0 = math.atan2(start[1] - centre[1], start[0] - centre[0])
        t1 = math.atan2(end[1] - centre[1], end[0] - centre[0])
        tm = math.atan2(through[1], through[0])
        sweep = (t1 - t0) % math.tau
        if (tm - t0) % math.tau > sweep:
            sweep -= math.tau
        n = 40
        return [
            (
                centre[0] + math.cos(t0 + sweep * i / n) * radius,
                centre[1] + math.sin(t0 + sweep * i / n) * radius,
            )
            for i in range(n + 1)
        ]

    away = (-ux, -uy)
    pts = arc((cx, cy), big, p_a, p_b, away) + arc(
        (c1x, c1y), small, p_b, p_a, away
    )
    p.d.polygon(pts, fill=col, outline=K, width=3)
    if stars:
        for sx, sy, sr in ((0.30, -0.26, 0.07), (0.44, 0.02, 0.05)):
            x, y, r = cx + sx * s, cy + sy * s, sr * s
            w = max(2, int(s * 0.03))
            p.d.line([(x - r, y), (x + r, y)], fill=K, width=w)
            p.d.line([(x, y - r), (x, y + r)], fill=K, width=w)


def weather_icon(p: Pen, kind: str, cx, cy, s, night: bool = False) -> None:
    """kind: clear, partly, cloud, rain, storm, snow, fog.

    ``night`` swaps the sun of a clear or partly cloudy sky for the moon; every
    other kind is drawn the same by day and night.
    """
    lw = max(3, int(s * 0.055))
    grey, pale = T("cloud_grey"), T("cloud_pale")
    d = p.d
    if kind == "clear":
        moon(p, cx, cy, s) if night else sun(p, cx, cy, s)
    elif kind == "partly":
        if night:
            moon(p, cx + 0.14 * s, cy - 0.17 * s, s * 0.9, stars=False, tilt=142)
        else:
            sun(p, cx + 0.13 * s, cy - 0.14 * s, s * 0.8)
        cloud(p, cx - 0.04 * s, cy + 0.12 * s, 0.8 * s, W)
    elif kind == "rain":
        cloud(p, cx, cy - 0.14 * s, 0.86 * s, grey)
        for i, dx in enumerate((-0.24, 0.0, 0.24)):
            x0 = cx + dx * s + 0.04 * s
            y0 = cy + 0.2 * s + (i % 2) * 0.05 * s
            d.line([(x0, y0), (x0 - 0.08 * s, y0 + 0.22 * s)], fill=B, width=lw)
            p.circle(x0, y0, lw // 2, fill=B)
            p.circle(x0 - 0.08 * s, y0 + 0.22 * s, lw // 2, fill=B)
    elif kind == "storm":
        cloud(p, cx, cy - 0.16 * s, 0.86 * s, grey)
        u = s / 100
        bolt = [
            (cx - 4 * u, cy + 10 * u),
            (cx + 16 * u, cy + 10 * u),
            (cx + 2 * u, cy + 28 * u),
            (cx + 14 * u, cy + 28 * u),
            (cx - 14 * u, cy + 54 * u),
            (cx - 6 * u, cy + 34 * u),
            (cx - 18 * u, cy + 34 * u),
        ]
        d.polygon(bolt, fill=Y, outline=K, width=2)
    elif kind == "snow":
        cloud(p, cx, cy - 0.16 * s, 0.86 * s, W)
        for dx, dy in ((-0.24, 0.3), (0.0, 0.4), (0.24, 0.3)):
            fx, fy, fr = cx + dx * s, cy + dy * s, 0.075 * s
            for k in range(3):
                a = k * math.pi / 3
                d.line(
                    [
                        (fx - math.cos(a) * fr, fy - math.sin(a) * fr),
                        (fx + math.cos(a) * fr, fy + math.sin(a) * fr),
                    ],
                    fill=B,
                    width=max(3, int(s * 0.035)),
                )
    elif kind == "fog":
        cloud(p, cx, cy - 0.2 * s, 0.66 * s, pale)
        for i, (dx, wd) in enumerate(((-0.05, 0.78), (0.08, 0.7), (-0.1, 0.6))):
            y0 = cy + 0.16 * s + i * 0.15 * s
            d.rounded_rectangle(
                [cx + (dx - wd / 2) * s, y0, cx + (dx + wd / 2) * s, y0 + lw],
                lw // 2,
                fill=K,
            )
    else:  # cloud
        cloud(p, cx + 0.2 * s, cy - 0.14 * s, 0.55 * s, pale)
        cloud(p, cx - 0.05 * s, cy + 0.06 * s, 0.86 * s, W)


def thermometer(p: Pen, cx, top, height, level, target, merc, ink=K) -> None:
    """``level`` and ``target`` are 0..1 up the stem (``target`` may be None)."""
    d = p.d
    rb = height * 0.15
    sw = rb * 0.52
    stem_bot = top + height - rb * 1.4
    d.rounded_rectangle(
        [cx - sw, top, cx + sw, stem_bot + rb], int(sw), fill=W, outline=K, width=3
    )
    p.circle(cx, top + height - rb, rb, fill=W, outline=K, width=3)
    p.circle(cx, top + height - rb, rb - 5, fill=merc)
    ytop = top + sw
    ybot = top + height - rb
    yl = ybot - (ybot - ytop) * level
    d.rectangle([cx - sw * 0.42, yl, cx + sw * 0.42, ybot], fill=merc)
    if target is not None:
        yt = ybot - (ybot - ytop) * target
        d.line([(cx + sw + 2, yt), (cx + sw + rb * 0.9, yt)], fill=ink, width=4)
        d.polygon(
            [(cx + sw + 2, yt), (cx + sw + 12, yt - 6), (cx + sw + 12, yt + 6)],
            fill=ink,
        )
    for k in range(5):
        y = ytop + (ybot - ytop) * k / 4
        d.line([(cx - sw - 8, y), (cx - sw - 2, y)], fill=ink, width=2)


def house_door(p: Pen, x, y, w, h, state: str, body) -> None:
    """A garage front. state: closed, open, opening, closing."""
    d = p.d
    roof_h = h * 0.26
    d.polygon([(x - 2, y + roof_h), (x + w / 2, y), (x + w + 2, y + roof_h)], fill=K)
    wall_t = y + roof_h
    wall_h = h - roof_h
    d.rectangle(
        [x + 3, wall_t, x + w - 3, y + h - 1], fill=T("wall"), outline=K, width=2
    )
    ix, iy, iw, ih = x + w * 0.12, wall_t + 5, w * 0.76, wall_h - 5
    d.rectangle([ix, iy, ix + iw, iy + ih], fill=K)
    frac = {"closed": 1.0, "open": 0.14, "opening": 0.5, "closing": 0.55}[state]
    ph = ih * frac
    d.rectangle([ix + 2, iy + 2, ix + iw - 2, iy + ph], fill=T("door"))
    for k in range(1, 5):
        yy = iy + 2 + (ph - 2) * k / 4
        d.line([(ix + 2, yy), (ix + iw - 2, yy)], fill=K, width=2)
    if state in ("open", "opening", "closing"):
        # headlights in the dark, so an open door reads as open
        yy = iy + ih - ih * 0.2
        lamp = W if body == Y else Y
        p.circle(ix + iw * 0.28, yy, max(3, iw * 0.045), fill=lamp)
        p.circle(ix + iw * 0.72, yy, max(3, iw * 0.045), fill=lamp)
    if state in ("opening", "closing"):
        ay = iy + ph + (ih - ph) * 0.5 + 2
        cx = ix + iw / 2
        s = min(iw * 0.12, 12)
        up = state == "opening"
        for off in (0, s * 1.1):
            shift = off if up else -off
            tip = -s * 0.6 if up else s * 0.6
            d.line(
                [
                    (cx - s, ay + shift - tip),
                    (cx, ay + shift + tip),
                    (cx + s, ay + shift - tip),
                ],
                fill=Y if body != Y else K,
                width=4,
            )


def cat_head(p: Pen, cx, cy, s) -> None:
    d = p.d
    r = 0.36 * s
    p.circle(cx, cy + 0.04 * s, r, fill=K)
    d.polygon(
        [
            (cx - r * 0.98, cy - 0.1 * s),
            (cx - r * 0.86, cy - 0.52 * s),
            (cx - r * 0.22, cy - 0.26 * s),
        ],
        fill=K,
    )
    d.polygon(
        [
            (cx + r * 0.98, cy - 0.1 * s),
            (cx + r * 0.86, cy - 0.52 * s),
            (cx + r * 0.22, cy - 0.26 * s),
        ],
        fill=K,
    )
    for sg in (-1, 1):
        ex, ey = cx + sg * r * 0.42, cy
        d.ellipse(
            [ex - 0.085 * s, ey - 0.095 * s, ex + 0.085 * s, ey + 0.095 * s], fill=G
        )
        d.rounded_rectangle(
            [ex - 0.02 * s, ey - 0.08 * s, ex + 0.02 * s, ey + 0.08 * s], 2, fill=K
        )
        for k in (-1, 0, 1):
            d.line(
                [
                    (cx + sg * r * 0.5, cy + 0.17 * s + k * 0.03 * s),
                    (cx + sg * r * 1.35, cy + 0.12 * s + k * 0.08 * s),
                ],
                fill=K,
                width=max(2, int(s * 0.025)),
            )
    d.polygon(
        [
            (cx - 0.045 * s, cy + 0.13 * s),
            (cx + 0.045 * s, cy + 0.13 * s),
            (cx, cy + 0.19 * s),
        ],
        fill=W,
    )


def ring(p: Pen, cx, cy, r, th, pct, col, body, center=None) -> None:
    d = p.d
    p.circle(cx, cy, r, fill=K)
    p.circle(cx, cy, r - 3, fill=T("track"))
    if pct >= 100:
        p.circle(cx, cy, r - 3, fill=col)
    elif pct > 0 and col:
        d.pieslice(
            [cx - r + 3, cy - r + 3, cx + r - 3, cy + r - 3],
            -90,
            -90 + 360 * pct / 100,
            fill=col,
        )
        a = math.radians(-90 + 360 * pct / 100)
        d.line(
            [(cx, cy), (cx + math.cos(a) * (r - 3), cy + math.sin(a) * (r - 3))],
            fill=K,
            width=3,
        )
        d.line([(cx, cy - r + 3), (cx, cy - r + th)], fill=K, width=3)
    p.circle(cx, cy, r - th, fill=body, outline=K, width=3)
    if center:
        center(cx, cy, r - th)


def check_mark(p: Pen, cx, cy, s, col=K) -> None:
    p.d.line(
        [
            (cx - s * 0.5, cy + s * 0.02),
            (cx - s * 0.15, cy + s * 0.38),
            (cx + s * 0.52, cy - s * 0.36),
        ],
        fill=col,
        width=max(4, int(s * 0.2)),
        joint="curve",
    )


def layers(p: Pen, x, y, w, h, pct, col, ink) -> None:
    """Side view of a print: rail, nozzle and a stack that grows with progress."""
    d = p.d
    bed_h = 8
    d.rectangle([x, y + h - bed_h, x + w, y + h], fill=ink)
    n = 12
    lh = (h - bed_h - 30) / n
    lit = round(n * pct / 100)
    ow = w * 0.56
    ox = x + (w - ow) / 2
    for i in range(lit):
        yy = y + h - bed_h - (i + 1) * lh
        d.rectangle(
            [ox, yy, ox + ow, yy + lh + 1],
            fill=col or ink,
            outline=ink,
            width=2 if lh > 6 else 1,
        )
    top = y + h - bed_h - lit * lh
    d.rectangle([x, y, x + w, y + 7], fill=ink)
    cxn = ox + ow * (0.3 + 0.4 * ((lit % 3) / 3))
    d.rectangle([cxn - 14, y + 7, cxn + 14, y + 22], fill=ink)
    d.polygon(
        [(cxn - 7, y + 22), (cxn + 7, y + 22), (cxn, max(y + 26, top - 4))], fill=ink
    )


def ramp(percent: float):
    """Claude gauge color: green under 70, yellow 70 to 89, red from 90."""
    return R if percent >= 90 else (Y if percent >= 70 else G)


def seg_dial(p: Pen, cx, cy, r, th, pct, col, n=20) -> None:
    off = T("dial_off")
    gap = math.radians(1.6)
    for i in range(n):
        a0 = math.pi + i * math.pi / n + gap
        a1 = math.pi + (i + 1) * math.pi / n - gap
        lit = (i + 0.5) / n * 100 <= pct
        r_in = r - th if lit else r - th * 0.55
        pts = []
        for k in range(4):
            a = a0 + (a1 - a0) * k / 3
            pts.append((cx + math.cos(a) * r, cy + math.sin(a) * r))
        for k in range(3, -1, -1):
            a = a0 + (a1 - a0) * k / 3
            pts.append((cx + math.cos(a) * r_in, cy + math.sin(a) * r_in))
        p.d.polygon(pts, fill=col if lit else off)


def seg_bar(p: Pen, x, y, w, h, pct, col, n=20, ink=W, off=None) -> None:
    sw = (w - (n - 1) * 2) / n
    for i in range(n):
        x0 = x + i * (sw + 2)
        lit = (i + 0.5) / n * 100 <= pct
        if lit:
            p.d.rectangle([x0, y, x0 + sw - 1, y + h], fill=col)
        elif off:
            p.d.rectangle(
                [x0, y, x0 + sw - 1, y + h],
                fill=off,
                outline=ink if ink != off else None,
                width=1,
            )
        else:
            p.d.rectangle(
                [x0, y, x0 + sw - 1, y + h], outline=ink, width=2 if sw > 9 else 1
            )


def meter_bar(p: Pen, x, y, w, h, pct, col, n=20) -> None:
    seg_bar(p, x, y, w, h, pct, col, n, K, off=T("bar_bg"))
