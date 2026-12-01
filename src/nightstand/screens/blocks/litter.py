"""The litter box block: cat head, state word, drawer and litter bars.

Reads the shown value ``("litter", word, drawer, litter, drawer_full, online)``
(the percents in 10 percent steps). The drawer bar is green and turns yellow from
90 percent or when the box says the drawer is full; the litter bar is blue and
turns yellow under 20 percent. A dot beside the word is green online, red offline.
The time of the last visit is not in the shown value, so it is not drawn.
"""

from __future__ import annotations

from nightstand.screens.blocks.common import field, whole, wide
from nightstand.screens.blocks.kit import (
    B,
    G,
    K,
    Look,
    Pen,
    R,
    Y,
    cap,
    cat_head,
    meter_bar,
)
from nightstand.screens.blocks.tints import T


def look(view, slot, context) -> Look:
    return Look(band=T("band_litter"))


def _percent(value) -> int | None:
    n = whole(value)
    return None if n is None else min(100, max(0, n))


def _bars(view):
    drawer = _percent(field(view.value, 2))
    litter = _percent(field(view.value, 3))
    full = field(view.value, 4) is True
    drawer_col = Y if full or (drawer is not None and drawer >= 90) else G
    litter_col = Y if litter is not None and litter < 20 else B
    return (
        ("Drawer", drawer, drawer_col),
        ("Litter", litter, litter_col),
    )


def _text(label, pct) -> str:
    return f"{label} {'--' if pct is None else pct}%"


def _dot(p: Pen, x, y, r, online) -> None:
    p.circle(x, y, r, fill=G if online is True else R, outline=K, width=2)


def render(draw, tile, view, context) -> None:
    p = Pen(draw, context.fonts)
    ix, iy, iw, ih, ink = tile.ix, tile.iy, tile.iw, tile.ih, tile.ink
    word = field(view.value, 1)
    word = word.strip() if isinstance(word, str) and word.strip() else "Unknown"
    word = word[:1].upper() + word[1:]
    online = field(view.value, 5)
    bars = _bars(view)
    offline = online is not True
    big = ih >= 190 or (wide(tile) and iw > 500)
    if wide(tile) and iw > 500:
        s = min(ih, 120)
        cat_head(p, ix + s / 2, iy + ih / 2, s * 0.98)
        tx = ix + s + 24
        avail = iw * 0.3
        wf = p.fit(word, "black", avail, ih * 0.5, 80, 30)
        p.top(tx, iy + 6, p.clip(word, wf, avail), wf, ink)
        _dot(p, tx + 8, iy + ih - 18, 8, online)
        p.top(
            tx + 24,
            iy + ih - 26,
            "Offline" if offline else "Online",
            p.font("bold", 21),
            ink,
        )
        bx = ix + iw * 0.52
        bw = iw * 0.48
        for i, (lab, pct, col) in enumerate(bars):
            yy = iy + 6 + i * (ih // 2)
            p.top(bx, yy, _text(lab, pct), p.font("bold", 22), ink)
            meter_bar(p, bx, yy + 28, bw, 14, pct or 0, col)
        return
    if big:
        s = min(iw * 0.55, ih * 0.38)
        cat_head(p, ix + s / 2, iy + s / 2, s)
        avail = iw - s - 18
        wf = p.fit(word, "black", avail, s * 0.6, 90, 28)
        p.mid(ix + s + 18, iy + s / 2, p.clip(word, wf, avail), wf, ink)
        y = iy + s + 14
        for lab, pct, col in bars:
            p.top(ix, y, _text(lab, pct), p.font("bold", 24), ink)
            meter_bar(p, ix, y + 32, iw, 22, pct or 0, col)
            y += 74
        _dot(p, ix + 8, y + 10, 8, online)
        p.top(
            ix + 24, y - 2, "Offline" if offline else "Online", p.font("bold", 22), ink
        )
        return
    s = min(ih * 0.78, iw * 0.32)
    cat_head(p, ix + s / 2, iy + ih / 2 - 2, s)
    tx = ix + s + 12
    avail = ix + iw - tx
    wf = p.fit(word, "black", avail - 18, 34, 34, 16)
    p.top(tx, iy + (0 if ih > 90 else -2), p.clip(word, wf, avail - 18), wf, ink)
    _dot(p, ix + iw - 6, iy + 10, 6, online)
    by = iy + cap(wf.size) + 10
    label, pct, col = bars[0]
    meter_bar(p, tx, by, avail, 12, pct or 0, col, n=10)
    p.top(tx, by + 20, _text(label, pct), p.font("bold", 17), ink)
    if ih >= 100:
        label, pct, col = bars[1]
        p.top(tx, by + 44, _text(label, pct), p.font("bold", 16), ink)
