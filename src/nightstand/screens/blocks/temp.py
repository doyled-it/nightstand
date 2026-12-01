"""The indoor temperature block: thermometer, whole degrees, and the target.

Reads the shown value ``("temp", degrees, target, mode)``. The mercury is red
while heating, blue while cooling and black otherwise.
"""

from __future__ import annotations

from nightstand.screens.blocks.common import field, whole, wide
from nightstand.screens.blocks.kit import B, K, Look, Pen, R, W, cap, thermometer
from nightstand.screens.blocks.tints import T


def look(view, slot, context) -> Look:
    return Look(band=T("band_temp"))


def _mode(mode) -> str:
    text = mode.lower() if isinstance(mode, str) else ""
    if "heat" in text:
        return "heating"
    if "cool" in text:
        return "cooling"
    return "holding"


def render(draw, tile, view, context) -> None:
    p = Pen(draw, context.fonts)
    ix, iy, iw, ih, ink = tile.ix, tile.iy, tile.iw, tile.ih, tile.ink
    degrees, target = whole(field(view.value, 1)), whole(field(view.value, 2))
    mode = _mode(field(view.value, 3))
    merc = {"heating": R, "cooling": B}.get(mode, K)
    level = None if degrees is None else min(1.0, max(0.0, (degrees - 55) / 30))
    tick = None if target is None else min(1.0, max(0.0, (target - 55) / 30))
    word = {"heating": "Heating to", "cooling": "Cooling to", "holding": "Holding at"}[
        mode
    ]
    height = min(ih, 300)
    rb = height * 0.15
    tcx = ix + max(22, rb + 8)
    thermometer(p, tcx, iy + (ih - height) / 2, height, level or 0.0, tick, merc, ink)
    tx = tcx + max(38, rb + 36)
    num = "--°" if degrees is None else f"{degrees}°"
    avail = ix + iw - tx
    goal = None if target is None else f"{word} {target}°"
    if wide(tile) or ih < 170:
        tf = p.fit(num, "black", avail, ih * 0.5, 150)
        p.top(tx, iy + 2, num, tf, ink)
        if goal:
            lf = p.fit(goal, "bold", avail, 28, 28, 14)
            p.top(tx, iy + cap(tf.size) + 12, goal, lf, ink)
        return
    tf = p.fit(num, "black", avail, ih * 0.4, 180)
    p.top(tx, iy + 6, num, tf, ink)
    if not goal:
        return
    y = iy + cap(tf.size) + 26
    lf = p.fit(word, "bold", avail, 34, 34, 14)
    p.top(tx, y, word, lf, ink)
    y += cap(lf.size) + 12
    tf2 = p.fit(f"{target}°", "black", avail - 36, 60, 90)
    p.pill(tx, y, f"{target}°", tf2, merc, W, padx=16, h=cap(tf2.size) + 20)
