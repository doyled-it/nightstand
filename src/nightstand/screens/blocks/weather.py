"""The weather block: icon, temperature, the condition, High and Low.

Reads the shown value ``("weather", now_temp, description, high, low, night)``
only. The tile body is a sky tint chosen from the description (clear, cloud,
rain). ``night`` is True from sunset to sunrise and swaps the sun for the moon on
a clear or partly cloudy sky. It is in the shown value, so the planner redraws
the tile at dusk and dawn and the clock alone never changes pixels.
"""

from __future__ import annotations

from nightstand.screens.blocks.common import field, whole, wide
from nightstand.screens.blocks.kit import K, Look, Pen, W, cap, weather_icon
from nightstand.screens.blocks.tints import T

#: Description (the frame's own phrases) to icon kind, matched on keywords.
_KINDS = (
    ("thunder", "storm"),
    ("snow", "snow"),
    ("fog", "fog"),
    ("rain", "rain"),
    ("shower", "rain"),
    ("drizzle", "rain"),
    ("partly", "partly"),
    ("mainly clear", "clear"),
    ("clear", "clear"),
    ("overcast", "cloud"),
    ("cloud", "cloud"),
)
_SKY = {
    "clear": "clear",
    "partly": "clear",
    "cloud": "cloud",
    "fog": "cloud",
    "rain": "rain",
    "storm": "rain",
    "snow": "cloud",
}


def kind_of(description) -> str:
    text = description.lower() if isinstance(description, str) else ""
    for word, kind in _KINDS:
        if word in text:
            return kind
    return "cloud"


def look(view, slot, context) -> Look:
    sky = _SKY[kind_of(field(view.value, 2))]
    return Look(body=T("sky_" + sky), band=T("band_" + sky))


def _deg(value) -> str:
    n = whole(value)
    return "--°" if n is None else f"{n}°"


def render(draw, tile, view, context) -> None:
    p = Pen(draw, context.fonts)
    ix, iy, iw, ih, ink = tile.ix, tile.iy, tile.iw, tile.ih, tile.ink
    now, desc = field(view.value, 1), field(view.value, 2)
    high, low = _deg(field(view.value, 3)), _deg(field(view.value, 4))
    kind = kind_of(desc)
    night = field(view.value, 5) is True
    label = desc if isinstance(desc, str) and desc else "Weather"
    num = _deg(now)
    if wide(tile):
        s = min(ih * 1.0, iw * 0.26)
        weather_icon(p, kind, ix + s / 2 + 4, iy + ih / 2, s * 0.92, night)
        tx = ix + s + 20
        rich = iw > 500
        tf = p.fit(
            num, "black", iw * (0.25 if rich else 0.3), ih * (0.62 if rich else 0.66)
        )
        p.top(tx, iy + (4 if rich else 0), num, tf, ink)
        cf = p.fit(
            label, "bold", iw * (0.28 if rich else 0.42), 30, 30 if rich else 24, 15
        )
        p.top(
            tx,
            iy + ih - cap(cf.size) - 2,
            p.clip(label, cf, iw * (0.28 if rich else 0.42)),
            cf,
            ink,
        )
        if rich:
            cols = [("High", high), ("Low", low)]
            x0 = ix + iw * 0.62
            cw = (iw * 0.38) / 2
            vf = p.fit("46°", "black", cw - 14, ih * 0.3, 70)
            for i, (lab, val) in enumerate(cols):
                cx = x0 + i * cw
                p.d.line([(cx - 8, iy + 4), (cx - 8, iy + ih - 4)], fill=ink, width=2)
                top = iy + (ih - cap(vf.size) - 30) / 2
                p.top(cx, top, lab, p.font("bold", 20), ink)
                p.top(cx, top + 32, val, vf, ink)
        return
    tall = ih > 150
    s = min(iw * (0.5 if tall else 0.42), ih * (0.46 if tall else 0.9))
    icx, icy = ix + s / 2, iy + s / 2 + (0 if tall else (ih - s) / 2)
    weather_icon(p, kind, icx, icy, s * 0.95, night)
    tx = ix + s + 10
    tf = p.fit(num, "black", ix + iw - tx, s * 0.62)
    p.top(tx, iy + (s - cap(tf.size)) / 2 - (4 if tall else 0), num, tf, ink)
    y = iy + s + 6
    if not tall:
        cf = p.fit(label, "bold", iw, 22, 22, 13)
        if ih >= 96:
            p.top(ix, iy + ih - cap(cf.size), p.clip(label, cf, iw), cf, ink)
        return
    cf = p.fit(label, "bold", iw, 40, 38, 18)
    p.top(ix, y, p.clip(label, cf, iw), cf, ink)
    y += cap(cf.size) + 16
    if ih > 250:
        x = ix
        for lab, val in (("High", high), ("Low", low)):
            x += (
                p.pill(x, y, f"{lab} {val}", p.font("black", 26), W, K, padx=14, h=46)
                + 8
            )
    else:
        p.top(ix, y, f"High {high}   Low {low}", p.font("bold", 22), ink)
